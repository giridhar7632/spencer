"""The sync protocol (plan section 8).

Push: every operation runs in its own SAVEPOINT inside one user transaction, so one rejected
operation never rolls back the others. A replayed op_id returns the stored result. A stale
`base_version` is a conflict resolved by last-writer-wins on the capped `client_updated_at`
(ties break on op_id), and the losing payload is written to `sync_conflicts`.

Validation is not repeated here: each entity goes through its own service's in-transaction
methods, the same code the REST endpoints run, so a change the API refuses is refused by sync.

Pull: each synced table is read after the cursor (tombstones included), the results are
merge-sorted by server_seq and cut to the limit. Sequence numbers are allocated under a per-user
row lock (ChangeRecorder), so sequence order is commit order and no change can be skipped.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import structlog
from pydantic import BaseModel, ValidationError
from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.db import user_transaction
from app.core.errors import AppError
from app.modules.accounts.schemas import AccountPut, PaymentMethod
from app.modules.accounts.service import AccountService
from app.modules.categories.schemas import CategoryPut
from app.modules.categories.service import CategoryService
from app.modules.income.schemas import IncomeSourcePut
from app.modules.income.service import IncomeSourceService
from app.modules.recurring.schemas import RecurringPut
from app.modules.recurring.service import RecurringService, local_today
from app.modules.sync.models import ProcessedOperation, SyncConflict
from app.modules.sync.schemas import (
    Change,
    EntityName,
    OpError,
    OpResult,
    PullOut,
    PushIn,
    PushOperation,
    PushOut,
)
from app.modules.transactions.schemas import OccurrencePut, TransactionPut
from app.modules.transactions.service import TransactionService
from app.modules.trips.schemas import TripPut
from app.modules.trips.service import TripService
from app.modules.users.service import CurrentUser
from app.shared.base_repository import to_record

log = structlog.get_logger(__name__)

# A phone with a clock far in the future must not win every conflict forever.
MAX_CLOCK_SKEW = timedelta(minutes=2)
# Codes that mean "a record this one points at has not arrived yet": the client retries later.
# (A missing rule for an occurrence surfaces as REFERENCE_NOT_FOUND from the foreign key.)
DEPENDENCY_CODES = frozenset(
    {
        "ACCOUNT_NOT_FOUND",
        "CATEGORY_NOT_FOUND",
        "TRIP_NOT_FOUND",
        "INCOME_SOURCE_NOT_FOUND",
        "REFERENCE_NOT_FOUND",
    }
)
# Server-side bookkeeping the phone has no business seeing.
PRIVATE_FIELDS = frozenset({"import_batch_id", "import_row_number", "notion_page_id"})
CLIENT_SOURCES = frozenset({"MANUAL", "VOICE"})


class PaymentDefaultData(BaseModel):
    payment_method: PaymentMethod
    account_id: uuid.UUID


Row = Any  # a model instance with the sync columns


@dataclass(frozen=True)
class Adapter:
    """How sync reads and writes one entity, always through that module's service."""

    get: Callable[[uuid.UUID, uuid.UUID], Awaitable[Row | None]]
    upsert: Callable[[uuid.UUID, uuid.UUID, dict[str, Any], datetime], Awaitable[Row]]
    delete: Callable[[uuid.UUID, uuid.UUID, datetime], Awaitable[Row | None]]
    changes: Callable[[uuid.UUID, int, int], Awaitable[list[Row]]]


def _fields(schema: type[BaseModel], data: dict[str, Any]) -> dict[str, Any]:
    """Only the fields the entity's PUT schema accepts. The phone's record also carries its own
    sync columns and timestamps, which the server owns."""
    return {k: v for k, v in data.items() if k in schema.model_fields}


def _transaction_fields(data: dict[str, Any]) -> dict[str, Any]:
    values = _fields(TransactionPut, data)
    # Rows from an import or a recurring rule keep their source; the server ignores it on edits.
    if values.get("source") not in CLIENT_SOURCES:
        values.pop("source", None)
    return values


def _record(row: Row) -> dict[str, Any]:
    return {k: v for k, v in to_record(row).items() if k not in PRIVATE_FIELDS}


class SyncService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        accounts = AccountService(session)
        categories = CategoryService(session)
        trips = TripService(session)
        income = IncomeSourceService(session)
        ledger = TransactionService(session)
        recurring = RecurringService(session)
        self._timezone = "Asia/Kolkata"  # replaced by the pushing user's timezone

        async def upsert_account(u: uuid.UUID, i: uuid.UUID, d: dict[str, Any], t: datetime) -> Row:
            return (
                await accounts.upsert_in_transaction(u, i, AccountPut(**_fields(AccountPut, d)), t)
            )[0]

        async def upsert_default(u: uuid.UUID, i: uuid.UUID, d: dict[str, Any], t: datetime) -> Row:
            body = PaymentDefaultData(**_fields(PaymentDefaultData, d))
            return (
                await accounts.upsert_default_in_transaction(
                    u, i, body.payment_method, body.account_id, t
                )
            )[0]

        async def upsert_category(
            u: uuid.UUID, i: uuid.UUID, d: dict[str, Any], t: datetime
        ) -> Row:
            return (
                await categories.upsert_in_transaction(
                    u, i, CategoryPut(**_fields(CategoryPut, d)), t
                )
            )[0]

        async def upsert_trip(u: uuid.UUID, i: uuid.UUID, d: dict[str, Any], t: datetime) -> Row:
            return (await trips.upsert_in_transaction(u, i, TripPut(**_fields(TripPut, d)), t))[0]

        async def upsert_income(u: uuid.UUID, i: uuid.UUID, d: dict[str, Any], t: datetime) -> Row:
            body = IncomeSourcePut(**_fields(IncomeSourcePut, d))
            return (await income.upsert_in_transaction(u, i, body, t))[0]

        async def upsert_transaction(
            u: uuid.UUID, i: uuid.UUID, d: dict[str, Any], t: datetime
        ) -> Row:
            if d.get("recurring_transaction_id"):  # an occurrence a phone created or decided on
                occurrence = OccurrencePut(**_fields(OccurrencePut, d))
                return (await ledger.upsert_occurrence_in_transaction(u, i, occurrence, t))[0]
            body = TransactionPut(**_transaction_fields(d))
            return (await ledger.upsert_in_transaction(u, i, body, t))[0]

        async def upsert_rule(u: uuid.UUID, i: uuid.UUID, d: dict[str, Any], t: datetime) -> Row:
            body = RecurringPut(**_fields(RecurringPut, d))
            today = local_today(self._timezone)
            saved = await recurring.upsert_in_transaction(
                u, i, body, today=today, client_updated_at=t
            )
            return saved[0]

        # Pull order does not matter (results are merged by server_seq).
        self._adapters: dict[str, Adapter] = {
            "account": Adapter(
                accounts.get_for_sync,
                upsert_account,
                accounts.delete_in_transaction,
                accounts.changes_since,
            ),
            "payment_method_default": Adapter(
                accounts.get_default_for_sync,
                upsert_default,
                accounts.delete_default_in_transaction,
                accounts.default_changes_since,
            ),
            "category": Adapter(
                categories.get_for_sync,
                upsert_category,
                categories.delete_in_transaction,
                categories.changes_since,
            ),
            "trip": Adapter(
                trips.get_for_sync, upsert_trip, trips.delete_in_transaction, trips.changes_since
            ),
            "income_source": Adapter(
                income.get_for_sync,
                upsert_income,
                income.delete_in_transaction,
                income.changes_since,
            ),
            "recurring_transaction": Adapter(
                recurring.get_for_sync,
                upsert_rule,
                recurring.delete_in_transaction,
                recurring.changes_since,
            ),
            "transaction": Adapter(
                ledger.get_for_sync,
                upsert_transaction,
                ledger.delete_in_transaction,
                ledger.changes_since,
            ),
        }

    # ---- push ------------------------------------------------------------------------------

    async def push(self, user: CurrentUser, body: PushIn) -> PushOut:
        results: list[OpResult] = []
        self._timezone = user.timezone
        async with user_transaction(self._session, user.id):
            for op in body.operations:
                results.append(await self._push_one(user.id, op))
        log.info(
            "sync_push",
            device_id=body.device_id,
            ops=len(results),
            **{
                s: sum(r.status == s for r in results)
                for s in ("applied", "duplicate", "conflict_resolved", "rejected")
            },
        )
        return PushOut(results=results)

    async def _push_one(self, user_id: uuid.UUID, op: PushOperation) -> OpResult:
        stored = await self._session.get(ProcessedOperation, op.op_id)
        if stored is not None and stored.user_id == user_id:
            return OpResult.model_validate(stored.result | {"status": "duplicate"})

        try:
            async with self._session.begin_nested():
                result = await self._apply(user_id, op)
        except ValidationError as exc:
            result = _rejected(op, "VALIDATION_ERROR", retryable=False, detail=_first_error(exc))
        except AppError as exc:
            if exc.code in DEPENDENCY_CODES:
                result = _rejected(op, "SYNC_DEPENDENCY_MISSING", retryable=True, detail=exc.code)
            else:
                existing = exc.extra.get("existing_id")
                result = _rejected(
                    op, exc.code, retryable=exc.retryable, detail=exc.detail, existing_id=existing
                )

        # A retryable rejection is not final: the same op must be able to apply later.
        if not (result.status == "rejected" and result.error and result.error.retryable):
            await self._remember(user_id, op, result)
        return result

    async def _apply(self, user_id: uuid.UUID, op: PushOperation) -> OpResult:
        adapter = self._adapters[op.entity]
        if op.kind == "upsert":
            if op.data is None:
                return _rejected(
                    op, "VALIDATION_ERROR", retryable=False, detail="upsert needs data"
                )
            if "id" in op.data and str(op.data["id"]) != str(op.entity_id):
                return _rejected(
                    op, "VALIDATION_ERROR", retryable=False, detail="data.id differs from entity_id"
                )

        current = await adapter.get(user_id, op.entity_id)
        when = _clamp(op.client_updated_at, current)

        if current is not None and op.base_version < current.version:
            return await self._resolve_conflict(user_id, op, adapter, current, when)

        row = await self._write(user_id, op, adapter, current, when)
        if row is None:  # deleting something the server never had (created and deleted offline)
            return OpResult(op_id=op.op_id, status="applied", version=0)
        return OpResult(
            op_id=op.op_id, status="applied", version=row.version, server_seq=row.server_seq
        )

    async def _write(
        self,
        user_id: uuid.UUID,
        op: PushOperation,
        adapter: Adapter,
        current: Row | None,
        when: datetime,
    ) -> Row | None:
        if op.kind == "upsert":
            return await adapter.upsert(user_id, op.entity_id, op.data or {}, when)
        if current is not None and current.deleted_at is not None:
            return current  # already a tombstone
        return await adapter.delete(user_id, op.entity_id, when)

    async def _resolve_conflict(
        self, user_id: uuid.UUID, op: PushOperation, adapter: Adapter, current: Row, when: datetime
    ) -> OpResult:
        """Last writer wins on the clamped client time; ties break on op_id."""
        server_op = await self._last_op_id(user_id, op.entity, op.entity_id)
        client_wins = (when, str(op.op_id)) > (current.client_updated_at, server_op)
        before = _record(current)
        server_version = current.version  # captured before the write bumps it
        if client_wins:
            row = await self._write(user_id, op, adapter, current, when) or current
            await self._log_conflict(user_id, op, "client", server_version, before)
            return OpResult(
                op_id=op.op_id,
                status="conflict_resolved",
                winner="client",
                version=row.version,
                server_seq=row.server_seq,
                record=_record(row),
            )
        losing = op.data if op.kind == "upsert" and op.data is not None else {"deleted": True}
        await self._log_conflict(user_id, op, "server", server_version, losing)
        return OpResult(
            op_id=op.op_id,
            status="conflict_resolved",
            winner="server",
            version=current.version,
            server_seq=current.server_seq,
            record=before,
        )

    async def _last_op_id(self, user_id: uuid.UUID, entity: str, entity_id: uuid.UUID) -> str:
        """The op behind the current version, for tie-breaks ("" after a REST write)."""
        result = await self._session.execute(
            select(ProcessedOperation.op_id, ProcessedOperation.result)
            .where(
                ProcessedOperation.user_id == user_id,
                ProcessedOperation.entity == entity,
                ProcessedOperation.entity_id == entity_id,
            )
            .order_by(desc(ProcessedOperation.created_at))
            .limit(5)
        )
        for op_id, stored in result.all():
            if stored.get("status") == "applied" or stored.get("winner") == "client":
                return str(op_id)
        return ""

    async def _log_conflict(
        self,
        user_id: uuid.UUID,
        op: PushOperation,
        winner: str,
        server_version: int,
        losing: dict[str, Any],
    ) -> None:
        self._session.add(
            SyncConflict(
                user_id=user_id,
                entity=op.entity,
                entity_id=op.entity_id,
                op_id=op.op_id,
                winner=winner,
                base_version=op.base_version,
                server_version=server_version,
                losing_payload=losing,
            )
        )
        await self._session.flush()

    async def _remember(self, user_id: uuid.UUID, op: PushOperation, result: OpResult) -> None:
        try:
            async with self._session.begin_nested():
                self._session.add(
                    ProcessedOperation(
                        op_id=op.op_id,
                        user_id=user_id,
                        entity=op.entity,
                        entity_id=op.entity_id,
                        result=result.model_dump(mode="json", exclude_none=True),
                    )
                )
                await self._session.flush()
        except IntegrityError:
            # The op_id belongs to someone else (a UUID collision or a forged id). The change itself
            # is already applied or refused; only the replay record is skipped.
            log.warning("sync_op_id_taken", entity=op.entity)

    # ---- pull ------------------------------------------------------------------------------

    async def pull(self, user: CurrentUser, cursor: int, limit: int) -> PullOut:
        found: list[tuple[int, EntityName, Row]] = []
        async with user_transaction(self._session, user.id):
            for name, adapter in self._adapters.items():
                for row in await adapter.changes(user.id, cursor, limit + 1):
                    found.append((row.server_seq, name, row))  # type: ignore[arg-type]
            found.sort(key=lambda item: item[0])
            page = found[:limit]
            changes = [
                Change(entity=name, server_seq=seq, record=_record(row)) for seq, name, row in page
            ]
        return PullOut(
            changes=changes,
            next_cursor=page[-1][0] if page else cursor,
            has_more=len(found) > limit,
        )

    async def snapshot(
        self, user: CurrentUser, page: int = 1000
    ) -> dict[str, list[dict[str, Any]]]:
        """Every live record of every synced entity, for the data export. One consistent read
        through the same adapters as pull, so a new entity type is exported automatically."""
        out: dict[str, list[dict[str, Any]]] = {}
        async with user_transaction(self._session, user.id):
            for name, adapter in self._adapters.items():
                records: list[dict[str, Any]] = []
                cursor = 0
                while True:
                    rows = await adapter.changes(user.id, cursor, page)
                    records += [_record(r) for r in rows if r.deleted_at is None]
                    if len(rows) < page:
                        break
                    cursor = rows[-1].server_seq
                out[name] = records
        return out


def _clamp(client_time: datetime, current: Row | None) -> datetime:
    """Cap the client's clock at now + 2 minutes, so a phone set in the future can't win forever.

    The plan also floored it at the record's created_at. On the server that is the upload time,
    not the edit time, so every offline edit made before the first sync would be raised to the
    same instant and the winner would come down to random op ids. A clock running slow only
    makes that device lose conflicts, which is safe, so there is no floor.
    """
    del current
    return min(client_time, utcnow() + MAX_CLOCK_SKEW)


def _rejected(
    op: PushOperation,
    code: str,
    *,
    retryable: bool,
    detail: str | None = None,
    existing_id: Any = None,
) -> OpResult:
    return OpResult(
        op_id=op.op_id,
        status="rejected",
        error=OpError(
            code=code,
            retryable=retryable,
            detail=detail,
            existing_id=str(existing_id) if existing_id else None,
        ),
    )


def _first_error(exc: ValidationError) -> str:
    first = exc.errors()[0]
    location = ".".join(str(p) for p in first.get("loc", ()))
    return f"{location}: {first.get('msg', 'invalid')}" if location else str(first.get("msg"))
