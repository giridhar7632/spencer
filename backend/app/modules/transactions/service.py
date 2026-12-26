import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.db import user_transaction
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.modules.accounts.service import AccountService
from app.modules.categories.service import CategoryService
from app.modules.income.service import IncomeSourceService
from app.modules.recurring.schedule import occurrence_id
from app.modules.transactions.domain import (
    ImportedTransaction,
    InvestmentAccountRequiredError,
    LedgerShape,
    RefundExceedsOriginalError,
    RefundTargetInvalidError,
    TransactionHasRefundsError,
    check_category_kind,
    check_refund_capacity,
    inference_side,
    validate_shape,
)
from app.modules.transactions.models import Transaction
from app.modules.transactions.repository import TransactionRepository, decode_cursor, encode_cursor
from app.modules.transactions.schemas import (
    IncomePut,
    InvestmentPut,
    OccurrencePut,
    RefundPut,
    TransactionFilters,
    TransactionPatch,
    TransactionPut,
    TransferPut,
)
from app.modules.trips.service import TripService
from app.modules.users.service import CurrentUser
from app.shared.change_recorder import ChangeRecorder

# Every field a client controls. `source` is set once at creation; `status` by the server.
LEDGER_FIELDS = (
    "type",
    "amount_paise",
    "occurred_on",
    "occurred_at",
    "description",
    "notes",
    "category_id",
    "payment_method",
    "from_account_id",
    "to_account_id",
    "income_source_id",
    "trip_id",
    "refund_of_transaction_id",
)


class OccurrenceIdMismatchError(UnprocessableError):
    code = "OCCURRENCE_ID_MISMATCH"
    title = "An occurrence's id must be derived from its rule and date"


class NotPendingError(ConflictError):
    code = "NOT_PENDING_APPROVAL"
    title = "Only an occurrence waiting for approval can be approved or skipped"


class PaymentDefaultMissingError(UnprocessableError):
    code = "PAYMENT_DEFAULT_MISSING"
    title = "No default account for this payment method; send the account explicitly"


class TransactionService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = TransactionRepository(session)
        self._accounts = AccountService(session)
        self._categories = CategoryService(session)
        self._trips = TripService(session)
        self._income = IncomeSourceService(session)

    # ---- reads ---------------------------------------------------------------------------

    async def get(self, user: CurrentUser, transaction_id: uuid.UUID) -> Transaction:
        async with user_transaction(self._session, user.id):
            return await self._require(user.id, transaction_id)

    async def list_page(
        self, user: CurrentUser, filters: TransactionFilters
    ) -> tuple[list[Transaction], str | None]:
        cursor = decode_cursor(filters.cursor) if filters.cursor else None
        criteria = filters.model_dump(exclude={"limit", "cursor"})
        async with user_transaction(self._session, user.id):
            rows = await self._repo.list_page(
                user.id, criteria, limit=filters.limit + 1, cursor=cursor
            )
        if len(rows) <= filters.limit:
            return rows, None
        page = rows[: filters.limit]
        return page, encode_cursor(page[-1].occurred_on, page[-1].id)

    async def since_in_transaction(
        self, user_id: uuid.UUID, start: date, types: tuple[str, ...]
    ) -> list[Transaction]:
        """For other modules: live transactions of `types` on or after `start` (newest first)."""
        return await self._repo.since(user_id, start, types)

    async def last_payment_method_in_transaction(self, user_id: uuid.UUID) -> str | None:
        """For other modules: the payment method of the most recently entered expense."""
        return await self._repo.last_payment_method(user_id)

    async def balances(self, user: CurrentUser, as_of: date | None) -> list[dict[str, Any]]:
        async with user_transaction(self._session, user.id):
            return await self.balances_in_transaction(user.id, as_of)

    async def balances_in_transaction(
        self, user_id: uuid.UUID, as_of: date | None
    ) -> list[dict[str, Any]]:
        """For other modules (inside their transaction), e.g. month-end balances in reports."""
        rows = await self._repo.balances(user_id, as_of)
        return [dict(row._mapping) for row in rows]

    # ---- writes --------------------------------------------------------------------------

    async def put(
        self, user: CurrentUser, transaction_id: uuid.UUID, body: TransactionPut
    ) -> tuple[Transaction, bool]:
        """Idempotent create-or-replace. Returns (transaction, created)."""
        async with user_transaction(self._session, user.id):
            return await self.upsert_in_transaction(user.id, transaction_id, body)

    # ---- sync (called inside the caller's transaction) ------------------------------------

    async def upsert_in_transaction(
        self,
        user_id: uuid.UUID,
        transaction_id: uuid.UUID,
        body: TransactionPut,
        client_updated_at: datetime | None = None,
    ) -> tuple[Transaction, bool]:
        """Create or replace with every ledger rule applied; a deleted id is restored."""
        values = body.model_dump(include=set(LEDGER_FIELDS))
        existing = await self._repo.get(user_id, transaction_id, include_deleted=True, lock=True)
        source = existing.source if existing is not None else body.source
        await self._prepare(user_id, transaction_id, values, source, existing)
        if existing is None:
            tx = Transaction(id=transaction_id, source=source, status="POSTED", **values)
            saved = await self._repo.save(
                user_id, tx, is_new=True, client_updated_at=client_updated_at
            )
            return saved, True
        restored = existing.deleted_at is not None
        if not (self._repo.apply_changes(existing, values) or restored):
            return existing, False  # idempotent replay
        existing.deleted_at = None
        saved = await self._repo.save(
            user_id, existing, is_new=False, client_updated_at=client_updated_at
        )
        return saved, False

    async def delete_in_transaction(
        self,
        user_id: uuid.UUID,
        transaction_id: uuid.UUID,
        client_updated_at: datetime | None = None,
    ) -> Transaction | None:
        """Tombstone. An expense with live refunds cannot be deleted."""
        tx = await self._repo.get(user_id, transaction_id, lock=True)
        if tx is None:
            return None
        if tx.type == "EXPENSE" and await self._repo.refunded_total(user_id, tx.id, excluding=None):
            raise TransactionHasRefundsError()
        tx.deleted_at = utcnow()
        return await self._repo.save(user_id, tx, is_new=False, client_updated_at=client_updated_at)

    async def get_for_sync(
        self, user_id: uuid.UUID, transaction_id: uuid.UUID
    ) -> Transaction | None:
        return await self._repo.get(user_id, transaction_id, include_deleted=True, lock=True)

    async def changes_since(self, user_id: uuid.UUID, cursor: int, limit: int) -> list[Transaction]:
        return await self._repo.changes_since(user_id, cursor, limit)

    async def patch(
        self, user: CurrentUser, transaction_id: uuid.UUID, body: TransactionPatch
    ) -> Transaction:
        changes = {name: getattr(body, name) for name in body.model_fields_set}
        async with user_transaction(self._session, user.id):
            tx = await self._require(user.id, transaction_id, lock=True)
            if not changes:
                return tx
            values = {name: getattr(tx, name) for name in LEDGER_FIELDS} | changes
            # A new payment method re-picks the account, unless the client also sent one.
            side = inference_side(values["type"])
            if side and changes.get("payment_method") and f"{side}_account_id" not in changes:
                values[f"{side}_account_id"] = None
            await self._prepare(user.id, transaction_id, values, tx.source, tx)
            if not self._repo.apply_changes(tx, values):
                return tx
            return await self._repo.save(user.id, tx, is_new=False)

    async def delete(self, user: CurrentUser, transaction_id: uuid.UUID) -> None:
        """Soft delete (tombstone, so sync can propagate it)."""
        async with user_transaction(self._session, user.id):
            if await self.delete_in_transaction(user.id, transaction_id) is None:
                raise NotFoundError("Transaction not found")

    # ---- recurring occurrences --------------------------------------------------------------

    async def prepare_template_in_transaction(
        self, user_id: uuid.UUID, rule_id: uuid.UUID, values: dict[str, Any]
    ) -> None:
        """Check a recurring rule as if it were a transaction (same shape, account and category
        rules), filling in the account from the payment method's default. Mutates `values`."""
        full = {
            "occurred_on": utcnow().date(),
            "occurred_at": None,
            "notes": None,
            "trip_id": None,
            "refund_of_transaction_id": None,
            **values,
        }
        await self._prepare(user_id, rule_id, full, "RECURRING", None)
        for key in ("from_account_id", "to_account_id"):
            values[key] = full[key]

    async def create_occurrence_in_transaction(
        self,
        user_id: uuid.UUID,
        rule_id: uuid.UUID,
        on: date,
        template: dict[str, Any],
        status: str,
    ) -> Transaction | None:
        """Create the occurrence of a rule on a date, unless it already exists in any state.

        A skipped or deleted occurrence keeps its row, so it is never created again. The id is
        deterministic, so a phone that created it offline and this server agree.
        """
        tx_id = occurrence_id(rule_id, on)
        if await self._repo.get(user_id, tx_id, include_deleted=True) is not None:
            return None
        values = {
            "type": template["type"],
            "amount_paise": template["amount_paise"],
            "occurred_on": on,
            "occurred_at": None,
            "description": template["description"],
            "notes": None,
            "category_id": template.get("category_id"),
            "payment_method": template.get("payment_method"),
            "from_account_id": template.get("from_account_id"),
            "to_account_id": template.get("to_account_id"),
            "income_source_id": template.get("income_source_id"),
            "trip_id": None,
            "refund_of_transaction_id": None,
        }
        await self._prepare(user_id, tx_id, values, "RECURRING", None)
        tx = Transaction(
            id=tx_id,
            source="RECURRING",
            status=status,
            recurring_transaction_id=rule_id,
            recurrence_occurrence_on=on,
            **values,
        )
        return await self._repo.save(user_id, tx, is_new=True)

    async def upsert_occurrence_in_transaction(
        self,
        user_id: uuid.UUID,
        transaction_id: uuid.UUID,
        body: OccurrencePut,
        client_updated_at: datetime | None = None,
    ) -> tuple[Transaction, bool]:
        """An occurrence from a phone (created offline, edited, approved or skipped)."""
        if transaction_id != occurrence_id(
            body.recurring_transaction_id, body.recurrence_occurrence_on
        ):
            raise OccurrenceIdMismatchError()
        values = body.model_dump(include=set(LEDGER_FIELDS))
        values.setdefault("refund_of_transaction_id", None)
        values.setdefault("trip_id", None)
        existing = await self._repo.get(user_id, transaction_id, include_deleted=True, lock=True)
        await self._prepare(user_id, transaction_id, values, "RECURRING", existing)
        values["status"] = body.status
        if existing is None:
            tx = Transaction(
                id=transaction_id,
                source="RECURRING",
                recurring_transaction_id=body.recurring_transaction_id,
                recurrence_occurrence_on=body.recurrence_occurrence_on,
                **values,
            )
            saved = await self._repo.save(
                user_id, tx, is_new=True, client_updated_at=client_updated_at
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

    async def decide(
        self, user: CurrentUser, transaction_id: uuid.UUID, approve: bool
    ) -> Transaction:
        """Approve (POSTED, counted from now on) or skip (SKIPPED, kept so it isn't recreated)."""
        async with user_transaction(self._session, user.id):
            tx = await self._require(user.id, transaction_id, lock=True)
            if tx.status != "PENDING_APPROVAL":
                raise NotPendingError()
            tx.status = "POSTED" if approve else "SKIPPED"
            return await self._repo.save(user.id, tx, is_new=False)

    async def put_transfer(
        self, user: CurrentUser, transaction_id: uuid.UUID, body: TransferPut
    ) -> tuple[Transaction, bool]:
        return await self.put(user, transaction_id, _as_transaction("TRANSFER", body.model_dump()))

    async def put_income(
        self, user: CurrentUser, transaction_id: uuid.UUID, body: IncomePut
    ) -> tuple[Transaction, bool]:
        return await self.put(user, transaction_id, _as_transaction("INCOME", body.model_dump()))

    async def put_investment(
        self, user: CurrentUser, transaction_id: uuid.UUID, body: InvestmentPut
    ) -> tuple[Transaction, bool]:
        return await self.put(
            user, transaction_id, _as_transaction("INVESTMENT", body.model_dump())
        )

    async def put_refund(
        self, user: CurrentUser, original_id: uuid.UUID, refund_id: uuid.UUID, body: RefundPut
    ) -> tuple[Transaction, bool]:
        values = body.model_dump() | {"refund_of_transaction_id": original_id}
        return await self.put(user, refund_id, _as_transaction("REFUND", values))

    # ---- imports (called by the imports module inside its transaction) --------------------

    async def insert_imported_in_transaction(
        self, user_id: uuid.UUID, rows: list[ImportedTransaction]
    ) -> None:
        """Bulk insert of historical rows. One sequence range is reserved for all of them, so
        they reach the phone on the next pull like any other change."""
        if not rows:
            return
        last = await ChangeRecorder(self._session).next_seq(user_id, len(rows))
        first = last - len(rows) + 1
        now = utcnow()
        await self._repo.insert_many(
            [
                {
                    "id": r.id,
                    "user_id": user_id,
                    "version": 1,
                    "server_seq": first + i,
                    "client_updated_at": now,
                    "created_at": r.created_at or now,
                    "updated_at": now,
                    "type": r.type,
                    "status": "POSTED",
                    "amount_paise": r.amount_paise,
                    "currency": "INR",
                    "occurred_on": r.occurred_on,
                    "description": r.description,
                    "notes": r.notes,
                    "category_id": r.category_id,
                    "payment_method": r.payment_method,
                    "from_account_id": r.from_account_id,
                    "to_account_id": r.to_account_id,
                    "trip_id": r.trip_id,
                    "source": "NOTION_IMPORT",
                    "import_batch_id": r.import_batch_id,
                    "import_row_number": r.import_row_number,
                }
                for i, r in enumerate(rows)
            ]
        )

    async def tombstone_import_batch_in_transaction(
        self, user_id: uuid.UUID, batch_id: uuid.UUID
    ) -> int:
        """Soft-delete every live transaction of an import batch, each with a new sequence
        number so the deletions sync. Returns how many were deleted."""
        ids = await self._repo.lock_batch_ids(user_id, batch_id)
        if not ids:
            return 0
        last = await ChangeRecorder(self._session).next_seq(user_id, len(ids))
        first = last - len(ids) + 1
        now = utcnow()
        await self._repo.tombstone_many(
            [
                {"id": tx_id, "server_seq": first + i, "deleted_at": now, "updated_at": now}
                for i, tx_id in enumerate(ids)
            ]
        )
        return len(ids)

    # ---- rules ---------------------------------------------------------------------------

    async def _prepare(
        self,
        user_id: uuid.UUID,
        transaction_id: uuid.UUID,
        values: dict[str, Any],
        source: str,
        existing: Transaction | None,
    ) -> None:
        """Fill in inferred fields, then check every ledger rule. Mutates `values`."""
        tx_type: str = values["type"]
        original = None
        if values["refund_of_transaction_id"] is not None:
            original = await self._load_refund_target(user_id, transaction_id, values)

        side = inference_side(tx_type)
        if side is not None and values[f"{side}_account_id"] is None:
            values[f"{side}_account_id"] = await self._infer_account(user_id, values)

        validate_shape(
            LedgerShape(
                type=tx_type,
                from_account_id=values["from_account_id"],
                to_account_id=values["to_account_id"],
                category_id=values["category_id"],
                income_source_id=values["income_source_id"],
                refund_of_transaction_id=values["refund_of_transaction_id"],
                source=source,
            )
        )
        await self._check_references(user_id, values, existing)

        if original is not None:
            already = await self._repo.refunded_total(
                user_id, original.id, excluding=transaction_id
            )
            check_refund_capacity(original.amount_paise, already, values["amount_paise"])
        if existing is not None and existing.type == "EXPENSE" and existing.deleted_at is None:
            refunded = await self._repo.refunded_total(user_id, existing.id, excluding=None)
            if refunded and tx_type != "EXPENSE":
                raise TransactionHasRefundsError()
            if refunded > values["amount_paise"]:
                raise RefundExceedsOriginalError(remaining_paise=0, refunded_paise=refunded)

    async def _load_refund_target(
        self, user_id: uuid.UUID, transaction_id: uuid.UUID, values: dict[str, Any]
    ) -> Transaction:
        original_id: uuid.UUID = values["refund_of_transaction_id"]
        # Locking the original serialises concurrent refunds of the same expense.
        original = (
            None if original_id == transaction_id else await self._repo.lock(user_id, original_id)
        )
        if original is None or original.type != "EXPENSE":
            raise RefundTargetInvalidError(field="refund_of_transaction_id")
        # Defaults: money goes back where it came from, under the same category.
        if values["category_id"] is None:
            values["category_id"] = original.category_id
        if values["payment_method"] is None:
            values["payment_method"] = original.payment_method
        if values["to_account_id"] is None:
            values["to_account_id"] = original.from_account_id
        return original

    async def _infer_account(self, user_id: uuid.UUID, values: dict[str, Any]) -> uuid.UUID | None:
        if values["type"] == "INCOME" and values["income_source_id"] is not None:
            source = await self._income.ensure_exists(user_id, values["income_source_id"])
            if source.default_account_id is not None:
                return source.default_account_id
        method = values["payment_method"]
        if method is None:
            return None  # validate_shape reports the missing account (or allows it for imports)
        account_id = await self._accounts.default_account_id(user_id, method)
        if account_id is None:
            raise PaymentDefaultMissingError(payment_method=method)
        return account_id

    async def _check_references(
        self, user_id: uuid.UUID, values: dict[str, Any], existing: Transaction | None
    ) -> None:
        for field in ("from_account_id", "to_account_id"):
            account_id = values[field]
            if account_id is None:
                continue
            unchanged = existing is not None and getattr(existing, field) == account_id
            # Keeping an archived account on an old record is fine; choosing one anew is not.
            account = await (
                self._accounts.ensure_exists(user_id, account_id)
                if unchanged
                else self._accounts.ensure_usable(user_id, account_id)
            )
            if field == "to_account_id" and values["type"] == "INVESTMENT":
                if account.type != "INVESTMENT":
                    raise InvestmentAccountRequiredError(field="to_account_id")
        if values["category_id"] is not None:
            category = await self._categories.ensure_exists(user_id, values["category_id"])
            check_category_kind(values["type"], category.kind)
        if values["trip_id"] is not None:
            await self._trips.ensure_exists(user_id, values["trip_id"])
        if values["income_source_id"] is not None:
            await self._income.ensure_exists(user_id, values["income_source_id"])

    async def _require(
        self, user_id: uuid.UUID, transaction_id: uuid.UUID, *, lock: bool = False
    ) -> Transaction:
        tx = await self._repo.get(user_id, transaction_id, lock=lock)
        if tx is None:
            raise NotFoundError("Transaction not found")
        return tx


def _as_transaction(tx_type: str, values: dict[str, Any]) -> TransactionPut:
    """Typed endpoints (transfers, income, ...) are thin wrappers over the generic PUT."""
    return TransactionPut.model_validate({**values, "type": tx_type})
