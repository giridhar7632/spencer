"""Recurring rules: create, edit, pause/resume, preview, and materialisation (plan section 14).

Materialisation creates every due occurrence up to the user's local today, with deterministic
ids, then moves the rule's `next_occurrence_on` past today. Running it twice creates nothing the
second time; a skipped or deleted occurrence keeps its row, so it is never created again.
Pausing stops it; resuming continues from today without filling in the paused period.
Editing a rule changes future occurrences only.
"""

import uuid
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.db import user_transaction
from app.core.errors import AppError, NotFoundError
from app.modules.recurring.models import RecurringTransaction
from app.modules.recurring.schedule import (
    Schedule,
    first_on_or_after,
    next_occurrence,
    occurrences,
)
from app.modules.recurring.schemas import RecurringPut
from app.modules.transactions.service import TransactionService
from app.modules.users.service import CurrentUser
from app.shared.base_repository import BaseRepository

log = structlog.get_logger(__name__)

SCHEDULE_FIELDS = ("frequency", "day_of_month", "start_on", "end_on")
TEMPLATE_FIELDS = (
    "type",
    "amount_paise",
    "description",
    "category_id",
    "payment_method",
    "from_account_id",
    "to_account_id",
    "income_source_id",
)


class RecurringRepository(BaseRepository[RecurringTransaction]):
    model = RecurringTransaction

    async def list_all(self, user_id: uuid.UUID) -> list[RecurringTransaction]:
        r = RecurringTransaction
        result = await self.session.execute(
            select(r)
            .where(r.user_id == user_id, r.deleted_at.is_(None))
            .order_by(r.next_occurrence_on, r.description)
        )
        return list(result.scalars())

    async def due(self, user_id: uuid.UUID, today: date) -> list[RecurringTransaction]:
        r = RecurringTransaction
        result = await self.session.execute(
            select(r)
            .where(
                r.user_id == user_id,
                r.deleted_at.is_(None),
                r.is_active.is_(True),
                r.next_occurrence_on <= today,
            )
            .order_by(r.id)
            .with_for_update()
        )
        return list(result.scalars())


def schedule_of(rule: RecurringTransaction | RecurringPut) -> Schedule:
    return Schedule(rule.frequency, rule.start_on, rule.day_of_month, rule.end_on)


def local_today(timezone: str, at: datetime | None = None) -> date:
    return (at or utcnow()).astimezone(ZoneInfo(timezone)).date()


class RecurringService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = RecurringRepository(session)
        self._ledger = TransactionService(session)

    # ---- REST ------------------------------------------------------------------------------

    async def list_all(self, user: CurrentUser) -> list[RecurringTransaction]:
        async with user_transaction(self._session, user.id):
            return await self._repo.list_all(user.id)

    async def put(
        self, user: CurrentUser, rule_id: uuid.UUID, body: RecurringPut
    ) -> tuple[RecurringTransaction, bool]:
        async with user_transaction(self._session, user.id):
            return await self.upsert_in_transaction(
                user.id, rule_id, body, today=local_today(user.timezone)
            )

    async def delete(self, user: CurrentUser, rule_id: uuid.UUID) -> None:
        """Stops the rule. The occurrences it already created stay as ordinary transactions."""
        async with user_transaction(self._session, user.id):
            if await self.delete_in_transaction(user.id, rule_id) is None:
                raise NotFoundError("Recurring rule not found")

    async def set_active(
        self, user: CurrentUser, rule_id: uuid.UUID, active: bool
    ) -> RecurringTransaction:
        async with user_transaction(self._session, user.id):
            rule = await self._require(user.id, rule_id)
            if rule.is_active == active:
                return rule
            rule.is_active = active
            if active:  # resume from today: the paused period is not filled in
                rule.next_occurrence_on = first_on_or_after(
                    schedule_of(rule), max(rule.start_on, local_today(user.timezone))
                )
            return await self._repo.save(user.id, rule, is_new=False)

    async def preview(self, user: CurrentUser, rule_id: uuid.UUID, count: int) -> list[date]:
        async with user_transaction(self._session, user.id):
            rule = await self._require(user.id, rule_id)
        if not rule.is_active:
            return []
        schedule = schedule_of(rule)
        dates: list[date] = []
        day = rule.next_occurrence_on
        while len(dates) < count and (rule.end_on is None or day <= rule.end_on):
            dates.append(day)
            day = next_occurrence(schedule, day)
        return dates

    # ---- inside the caller's transaction (sync, worker) ------------------------------------

    async def upsert_in_transaction(
        self,
        user_id: uuid.UUID,
        rule_id: uuid.UUID,
        body: RecurringPut,
        *,
        today: date,
        client_updated_at: datetime | None = None,
    ) -> tuple[RecurringTransaction, bool]:
        values = body.model_dump(exclude={"next_occurrence_on"})
        template = {k: values[k] for k in TEMPLATE_FIELDS}
        await self._ledger.prepare_template_in_transaction(user_id, rule_id, template)
        values.update(template)
        existing = await self._repo.get(user_id, rule_id, include_deleted=True, lock=True)
        schedule_changed = existing is None or any(
            getattr(existing, f) != values[f] for f in SCHEDULE_FIELDS
        )
        if body.next_occurrence_on is not None:
            values["next_occurrence_on"] = body.next_occurrence_on
        elif schedule_changed:
            # A new or rescheduled rule starts from today: past dates are not filled in.
            values["next_occurrence_on"] = first_on_or_after(
                schedule_of(body), max(body.start_on, today)
            )
        if existing is None:
            rule = RecurringTransaction(id=rule_id, **values)
            saved = await self._repo.save(
                user_id, rule, is_new=True, client_updated_at=client_updated_at
            )
            return saved, True
        restored = existing.deleted_at is not None
        if not (self._repo.apply_changes(existing, values) or restored):
            return existing, False
        existing.deleted_at = None
        saved = await self._repo.save(
            user_id, existing, is_new=False, client_updated_at=client_updated_at
        )
        return saved, False

    async def delete_in_transaction(
        self, user_id: uuid.UUID, rule_id: uuid.UUID, client_updated_at: datetime | None = None
    ) -> RecurringTransaction | None:
        rule = await self._repo.get(user_id, rule_id, lock=True)
        if rule is None:
            return None
        rule.deleted_at = utcnow()
        return await self._repo.save(
            user_id, rule, is_new=False, client_updated_at=client_updated_at
        )

    async def get_for_sync(
        self, user_id: uuid.UUID, rule_id: uuid.UUID
    ) -> RecurringTransaction | None:
        return await self._repo.get(user_id, rule_id, include_deleted=True, lock=True)

    async def changes_since(
        self, user_id: uuid.UUID, cursor: int, limit: int
    ) -> list[RecurringTransaction]:
        return await self._repo.changes_since(user_id, cursor, limit)

    async def materialize_in_transaction(self, user_id: uuid.UUID, today: date) -> int:
        """Create every due occurrence up to `today`. Returns how many were created."""
        created = 0
        for rule in await self._repo.due(user_id, today):
            schedule = schedule_of(rule)
            template: dict[str, Any] = {k: getattr(rule, k) for k in TEMPLATE_FIELDS}
            status = "POSTED" if rule.approval_mode == "AUTO" else "PENDING_APPROVAL"
            for on in occurrences(schedule, rule.next_occurrence_on, today):
                try:
                    async with self._session.begin_nested():
                        tx = await self._ledger.create_occurrence_in_transaction(
                            user_id, rule.id, on, template, status
                        )
                except AppError as exc:
                    # E.g. its account was archived since. Skip this one, keep the others.
                    log.warning("occurrence_refused", code=exc.code)
                    continue
                created += tx is not None
            rule.next_occurrence_on = next_occurrence(schedule, today)
            await self._repo.save(user_id, rule, is_new=False)
        return created

    async def materialize(self, user: CurrentUser, at: datetime | None = None) -> int:
        async with user_transaction(self._session, user.id):
            return await self.materialize_in_transaction(user.id, local_today(user.timezone, at))

    async def _require(self, user_id: uuid.UUID, rule_id: uuid.UUID) -> RecurringTransaction:
        rule = await self._repo.get(user_id, rule_id, lock=True)
        if rule is None:
            raise NotFoundError("Recurring rule not found")
        return rule
