import base64
import json
import uuid
from datetime import date
from typing import Any

from sqlalchemy import Row, func, insert, or_, select, text, tuple_, update

from app.core.errors import UnprocessableError
from app.modules.transactions.models import Transaction
from app.shared.base_repository import BaseRepository


class InvalidCursorError(UnprocessableError):
    code = "INVALID_CURSOR"
    title = "Pagination cursor is invalid"


def encode_cursor(occurred_on: date, transaction_id: uuid.UUID) -> str:
    raw = json.dumps([occurred_on.isoformat(), str(transaction_id)]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[date, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        day, tx_id = json.loads(base64.urlsafe_b64decode(padded))
        return date.fromisoformat(day), uuid.UUID(tx_id)
    except (ValueError, TypeError) as exc:
        raise InvalidCursorError() from exc


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


BALANCES_SQL = text(
    """
    SELECT a.id AS account_id, a.name, a.type, a.is_archived,
           a.opening_balance_paise, a.opening_balance_on,
           a.opening_balance_paise + COALESCE(SUM(le.delta_paise) FILTER (
               WHERE (a.opening_balance_on IS NULL OR le.occurred_on >= a.opening_balance_on)
                 AND (CAST(:as_of AS date) IS NULL OR le.occurred_on <= CAST(:as_of AS date))
           ), 0) AS balance_paise
      FROM app.accounts a
      LEFT JOIN app.ledger_entries le ON le.account_id = a.id AND le.user_id = a.user_id
     WHERE a.user_id = :user_id AND a.deleted_at IS NULL
     GROUP BY a.id
     ORDER BY a.sort_order, a.name
    """
)


class TransactionRepository(BaseRepository[Transaction]):
    model = Transaction

    async def insert_many(self, rows: list[dict[str, Any]]) -> None:
        """Bulk insert of fully stamped rows (sync columns included by the caller)."""
        if rows:
            await self.session.execute(insert(Transaction), rows)

    async def lock_batch_ids(self, user_id: uuid.UUID, batch_id: uuid.UUID) -> list[uuid.UUID]:
        result = await self.session.execute(
            select(Transaction.id)
            .where(
                Transaction.user_id == user_id,
                Transaction.import_batch_id == batch_id,
                Transaction.deleted_at.is_(None),
            )
            .order_by(Transaction.import_row_number)
            .with_for_update()
        )
        return list(result.scalars())

    async def tombstone_many(self, rows: list[dict[str, Any]]) -> None:
        """rows: {id, server_seq, deleted_at} for each transaction to soft-delete."""
        if rows:
            await self.session.execute(
                update(Transaction).values(version=Transaction.version + 1), rows
            )

    async def list_page(
        self,
        user_id: uuid.UUID,
        filters: dict[str, Any],
        *,
        limit: int,
        cursor: tuple[date, uuid.UUID] | None,
    ) -> list[Transaction]:
        t = Transaction
        stmt = select(t).where(
            t.user_id == user_id, t.deleted_at.is_(None), t.status == filters["status"]
        )
        if filters.get("date_from"):
            stmt = stmt.where(t.occurred_on >= filters["date_from"])
        if filters.get("date_to"):
            stmt = stmt.where(t.occurred_on <= filters["date_to"])
        for column in ("type", "category_id", "trip_id", "payment_method", "source"):
            if filters.get(column) is not None:
                stmt = stmt.where(getattr(t, column) == filters[column])
        if filters.get("account_id") is not None:
            account = filters["account_id"]
            stmt = stmt.where(or_(t.from_account_id == account, t.to_account_id == account))
        if filters.get("q"):
            pattern = f"%{_escape_like(filters['q'])}%"
            stmt = stmt.where(
                or_(t.description.ilike(pattern, escape="\\"), t.notes.ilike(pattern, escape="\\"))
            )
        if cursor is not None:
            stmt = stmt.where(tuple_(t.occurred_on, t.id) < tuple_(*cursor))
        stmt = stmt.order_by(t.occurred_on.desc(), t.id.desc()).limit(limit)
        result = await self.session.execute(stmt)
        return list(result.scalars())

    async def since(
        self, user_id: uuid.UUID, start: date, types: tuple[str, ...]
    ) -> list[Transaction]:
        """Live, not skipped, of the given types, on or after `start`; newest first."""
        t = Transaction
        stmt = (
            select(t)
            .where(
                t.user_id == user_id,
                t.deleted_at.is_(None),
                t.status != "SKIPPED",
                t.type.in_(types),
                t.occurred_on >= start,
            )
            .order_by(t.occurred_on.desc(), t.created_at.desc())
            .limit(500)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def last_payment_method(self, user_id: uuid.UUID) -> str | None:
        t = Transaction
        stmt = (
            select(t.payment_method)
            .where(
                t.user_id == user_id,
                t.deleted_at.is_(None),
                t.type == "EXPENSE",
                t.payment_method.is_not(None),
            )
            .order_by(t.created_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def lock(self, user_id: uuid.UUID, transaction_id: uuid.UUID) -> Transaction | None:
        return await self.get(user_id, transaction_id, lock=True)

    async def refunded_total(
        self, user_id: uuid.UUID, original_id: uuid.UUID, *, excluding: uuid.UUID | None
    ) -> int:
        t = Transaction
        stmt = select(func.coalesce(func.sum(t.amount_paise), 0)).where(
            t.user_id == user_id,
            t.refund_of_transaction_id == original_id,
            t.deleted_at.is_(None),
            t.status != "SKIPPED",
        )
        if excluding is not None:
            stmt = stmt.where(t.id != excluding)
        return int((await self.session.execute(stmt)).scalar_one())

    async def balances(self, user_id: uuid.UUID, as_of: date | None) -> list[Row[Any]]:
        result = await self.session.execute(BALANCES_SQL, {"user_id": user_id, "as_of": as_of})
        return list(result.all())
