import uuid
from typing import Any

from sqlalchemy import insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.imports.models import ImportBatch, ImportRow

# Read-only queries over the ledger, used for duplicate detection, reconciliation and export.
# Writes to transactions always go through TransactionService.
EXISTING_KEYS_SQL = text(
    """
    SELECT t.occurred_on, t.description, t.amount_paise, t.payment_method, c.name AS category
      FROM app.transactions t
      LEFT JOIN app.categories c ON c.user_id = t.user_id AND c.id = t.category_id
     WHERE t.user_id = :user_id AND t.deleted_at IS NULL
       AND t.type IN ('EXPENSE', 'INVESTMENT')
    """
)
BATCH_TOTALS_SQL = text(
    """
    SELECT t.category_id, t.payment_method, t.type,
           COUNT(*) AS count, SUM(t.amount_paise)::bigint AS total
      FROM app.transactions t
     WHERE t.user_id = :user_id AND t.import_batch_id = :batch_id AND t.deleted_at IS NULL
     GROUP BY t.category_id, t.payment_method, t.type
    """
)
EXTERNAL_REFUNDS_SQL = text(
    """
    SELECT EXISTS (
      SELECT 1 FROM app.transactions r
        JOIN app.transactions o ON o.user_id = r.user_id AND o.id = r.refund_of_transaction_id
       WHERE r.user_id = :user_id AND o.import_batch_id = :batch_id
         AND r.deleted_at IS NULL
         AND r.import_batch_id IS DISTINCT FROM :batch_id
    )
    """
)
EXPORT_SQL = text(
    """
    SELECT t.occurred_on, t.description, c.name AS category, t.amount_paise, t.notes,
           t.created_at, t.payment_method, tr.name AS trip, t.type, t.deleted_at
      FROM app.transactions t
      LEFT JOIN app.categories c ON c.user_id = t.user_id AND c.id = t.category_id
      LEFT JOIN app.trips tr ON tr.user_id = t.user_id AND tr.id = t.trip_id
     WHERE t.user_id = :user_id AND t.import_batch_id = :batch_id
     ORDER BY t.import_row_number
    """
)


class ImportRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ---- batches -------------------------------------------------------------------------

    def add_batch(self, batch: ImportBatch) -> None:
        self.session.add(batch)

    async def get_batch(
        self, user_id: uuid.UUID, batch_id: uuid.UUID, *, lock: bool = False
    ) -> ImportBatch | None:
        stmt = select(ImportBatch).where(ImportBatch.user_id == user_id, ImportBatch.id == batch_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_batches(self, user_id: uuid.UUID, limit: int) -> list[ImportBatch]:
        result = await self.session.execute(
            select(ImportBatch)
            .where(ImportBatch.user_id == user_id)
            .order_by(ImportBatch.created_at.desc(), ImportBatch.id.desc())
            .limit(limit)
        )
        return list(result.scalars())

    async def committed_batch_with_hash(
        self, user_id: uuid.UUID, sha256: str, *, excluding: uuid.UUID | None = None
    ) -> uuid.UUID | None:
        stmt = select(ImportBatch.id).where(
            ImportBatch.user_id == user_id,
            ImportBatch.file_sha256 == sha256,
            ImportBatch.status == "COMMITTED",
        )
        if excluding is not None:
            stmt = stmt.where(ImportBatch.id != excluding)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    # ---- rows ----------------------------------------------------------------------------

    async def add_rows(self, rows: list[dict[str, Any]]) -> None:
        await self.session.execute(insert(ImportRow), rows)

    async def rows(self, batch_id: uuid.UUID) -> list[ImportRow]:
        result = await self.session.execute(
            select(ImportRow).where(ImportRow.batch_id == batch_id).order_by(ImportRow.row_number)
        )
        return list(result.scalars())

    async def rows_page(
        self, batch_id: uuid.UUID, *, status: str | None, after: int, limit: int
    ) -> list[ImportRow]:
        stmt = select(ImportRow).where(ImportRow.batch_id == batch_id, ImportRow.row_number > after)
        if status is not None:
            stmt = stmt.where(ImportRow.status == status)
        result = await self.session.execute(stmt.order_by(ImportRow.row_number).limit(limit))
        return list(result.scalars())

    async def get_row(self, batch_id: uuid.UUID, row_number: int) -> ImportRow | None:
        result = await self.session.execute(
            select(ImportRow)
            .where(ImportRow.batch_id == batch_id, ImportRow.row_number == row_number)
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def update_rows(self, values: list[dict[str, Any]]) -> None:
        """Bulk UPDATE by primary key: each dict carries batch_id and row_number."""
        if values:
            await self.session.execute(update(ImportRow), values)

    async def reset_rows(self, batch_id: uuid.UUID) -> None:
        await self.session.execute(
            update(ImportRow)
            .where(ImportRow.batch_id == batch_id)
            .values(status="PENDING", included=False, parsed=None, errors=None, duplicate_of=None)
        )

    # ---- ledger reads --------------------------------------------------------------------

    async def existing_keys(self, user_id: uuid.UUID) -> list[Any]:
        return list((await self.session.execute(EXISTING_KEYS_SQL, {"user_id": user_id})).all())

    async def batch_totals(self, user_id: uuid.UUID, batch_id: uuid.UUID) -> list[Any]:
        params = {"user_id": user_id, "batch_id": batch_id}
        return list((await self.session.execute(BATCH_TOTALS_SQL, params)).mappings().all())

    async def has_external_refunds(self, user_id: uuid.UUID, batch_id: uuid.UUID) -> bool:
        params = {"user_id": user_id, "batch_id": batch_id}
        return bool((await self.session.execute(EXTERNAL_REFUNDS_SQL, params)).scalar_one())

    async def export_rows(self, user_id: uuid.UUID, batch_id: uuid.UUID) -> list[Any]:
        params = {"user_id": user_id, "batch_id": batch_id}
        return list((await self.session.execute(EXPORT_SQL, params)).mappings().all())
