"""Notion import: upload -> map -> validate -> commit -> (rollback).

Nothing touches the ledger until commit. Commit re-plans every row against fresh data, writes
everything in one database transaction, reads the result back from the ledger and refuses to
finish unless the counts and totals match exactly.
"""

import hashlib
import uuid
from collections import Counter
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.db import user_transaction
from app.core.errors import AppError, ConflictError, NotFoundError, UnprocessableError
from app.core.ids import uuid7
from app.modules.accounts.domain import type_allowed_for_method
from app.modules.accounts.service import AccountService
from app.modules.categories.service import CategoryService
from app.modules.imports.csv_io import CsvFileError, read_category_names, read_csv, write_csv
from app.modules.imports.models import ImportBatch, ImportRow
from app.modules.imports.parsers import normalize_text
from app.modules.imports.planner import (
    TARGETS,
    ExistingCategory,
    ImportOptions,
    ImportPlan,
    PlanContext,
    duplicate_key,
    fingerprint,
    mapping_problems,
    plan_import,
    raw_statistics,
    suggest_mapping,
)
from app.modules.imports.repository import ImportRepository
from app.modules.imports.schemas import (
    ImportOptionsIn,
    InvestmentOptions,
    MappingPut,
    PaymentAccounts,
)
from app.modules.imports.summaries import inactive_usage, parsed_json, preview_of
from app.modules.transactions.domain import ImportedTransaction
from app.modules.transactions.service import TransactionService
from app.modules.trips.service import TripService
from app.modules.users.service import CurrentUser

SAMPLE_ROWS = 20
EXPORT_HEADERS = [
    "Date",
    "Name",
    "Category",
    "Amount",
    "Notes",
    "Created",
    "Payment Method",
    "Trip",
    "Type",
    "Deleted",
]
_METHOD_LABEL = {"UPI": "UPI", "CARD": "Card", "CASH": "Cash"}


class ImportFileError(UnprocessableError):
    code = "IMPORT_FILE_INVALID"
    title = "The file cannot be imported"


class ImportTooLargeError(AppError):
    status_code = 413
    code = "IMPORT_TOO_LARGE"
    title = "The file is too large to import"


class ImportAlreadyCommittedError(ConflictError):
    code = "IMPORT_ALREADY_COMMITTED"
    title = "This file has already been imported"


class ImportStateError(ConflictError):
    code = "IMPORT_INVALID_STATE"
    title = "The import is not in a state that allows this"


class ImportMappingError(UnprocessableError):
    code = "IMPORT_MAPPING_INVALID"
    title = "The column mapping is not usable"


class ImportOptionsError(UnprocessableError):
    code = "IMPORT_OPTIONS_INVALID"
    title = "The import options are not usable"


class ImportStaleError(ConflictError):
    code = "IMPORT_STALE"
    title = "Your data changed since validation; validate again"


class ImportRowInvalidError(UnprocessableError):
    code = "IMPORT_ROW_INVALID"
    title = "An invalid row cannot be included"


class ImportReconciliationError(ConflictError):
    code = "IMPORT_RECONCILIATION_FAILED"
    title = "The ledger did not match the file; nothing was imported"


class ImportHasDependentsError(ConflictError):
    code = "IMPORT_HAS_DEPENDENTS"
    title = "Later refunds point at imported expenses; delete them first"


def _require_state(batch: ImportBatch, *allowed: str) -> None:
    if batch.status not in allowed:
        raise ImportStateError(status=batch.status, allowed=list(allowed))


class ImportService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = ImportRepository(session)
        self._accounts = AccountService(session)
        self._categories = CategoryService(session)
        self._trips = TripService(session)
        self._ledger = TransactionService(session)

    # ---- upload --------------------------------------------------------------------------

    async def upload(
        self,
        user: CurrentUser,
        filename: str | None,
        data: bytes,
        categories_data: bytes | None = None,
    ) -> ImportBatch:
        try:
            parsed = read_csv(data)
            extra = read_category_names(categories_data) if categories_data else []
        except CsvFileError as exc:
            if exc.code == "IMPORT_TOO_LARGE":
                raise ImportTooLargeError(exc.message) from exc
            raise ImportFileError(exc.message, reason=exc.code) from exc
        sha256 = hashlib.sha256(data).hexdigest()
        async with user_transaction(self._session, user.id):
            existing = await self._repo.committed_batch_with_hash(user.id, sha256)
            if existing is not None:
                raise ImportAlreadyCommittedError(existing_batch_id=str(existing))
            batch = ImportBatch(
                id=uuid7(),
                user_id=user.id,
                filename=(filename or "").rsplit("/", 1)[-1][:200] or None,
                file_sha256=sha256,
                status="UPLOADED",
                source_meta={
                    "headers": parsed.headers,
                    "row_count": len(parsed.rows),
                    "blank_rows": parsed.blank_rows,
                    "had_bom": parsed.had_bom,
                    "extra_categories": extra,
                    "sample": [
                        dict(zip(parsed.headers, cells, strict=False))
                        for cells in parsed.rows[:SAMPLE_ROWS]
                    ],
                },
                column_mapping=suggest_mapping(parsed.headers),
                options=(await self._default_options(user)).model_dump(mode="json"),
            )
            self._repo.add_batch(batch)
            await self._session.flush()
            await self._repo.add_rows(
                [
                    {
                        "batch_id": batch.id,
                        "row_number": number,
                        "user_id": user.id,
                        "raw": cells,
                        "fingerprint": fingerprint(cells),
                        "status": "PENDING",
                        "included": False,
                    }
                    for number, cells in enumerate(parsed.rows, start=1)
                ]
            )
            return batch

    async def _default_options(self, user: CurrentUser) -> ImportOptionsIn:
        defaults = await self._accounts.defaults_in_transaction(user.id)
        accounts = await self._accounts.list_in_transaction(user.id)
        investment = [a for a in accounts if a.type == "INVESTMENT" and not a.is_archived]
        return ImportOptionsIn(
            payment_accounts=PaymentAccounts(
                UPI=defaults.get("UPI"), CARD=defaults.get("CARD"), CASH=defaults.get("CASH")
            ),
            investment=InvestmentOptions(
                account_id=investment[0].id if len(investment) == 1 else None
            ),
            timezone=user.timezone,
        )

    # ---- reads ---------------------------------------------------------------------------

    async def get(self, user: CurrentUser, batch_id: uuid.UUID) -> ImportBatch:
        async with user_transaction(self._session, user.id):
            return await self._require(user.id, batch_id)

    async def list_batches(self, user: CurrentUser, limit: int) -> list[ImportBatch]:
        async with user_transaction(self._session, user.id):
            return await self._repo.list_batches(user.id, limit)

    async def rows_page(
        self, user: CurrentUser, batch_id: uuid.UUID, status: str | None, after: int, limit: int
    ) -> tuple[ImportBatch, list[ImportRow]]:
        async with user_transaction(self._session, user.id):
            batch = await self._require(user.id, batch_id)
            rows = await self._repo.rows_page(batch.id, status=status, after=after, limit=limit)
            return batch, rows

    # ---- mapping -------------------------------------------------------------------------

    async def set_mapping(
        self, user: CurrentUser, batch_id: uuid.UUID, body: MappingPut
    ) -> ImportBatch:
        async with user_transaction(self._session, user.id):
            batch = await self._require(user.id, batch_id, lock=True)
            _require_state(batch, "UPLOADED", "MAPPED", "VALIDATED")
            given: dict[str, str | None] = {str(k): v for k, v in body.mapping.items()}
            mapping = {target: given.get(target) for target in TARGETS}
            problems = mapping_problems(mapping, batch.source_meta["headers"])
            if problems:
                raise ImportMappingError(problems=problems)
            await self._check_options(user.id, body.options)
            await self._repo.reset_rows(batch.id)
            batch.column_mapping = mapping
            batch.options = body.options.model_dump(mode="json")
            batch.status = "MAPPED"
            batch.validation_stats = None
            batch.validated_at = None
            batch.updated_at = utcnow()
            await self._session.flush()
            return batch

    async def _check_options(self, user_id: uuid.UUID, options: ImportOptionsIn) -> None:
        # Historical rows may point at archived accounts, but the types must still make sense.
        types = {a.id: a.type for a in await self._accounts.list_in_transaction(user_id)}
        problems = []
        for method, account_id in options.payment_accounts.model_dump().items():
            if account_id is None:
                continue
            if account_id not in types:
                problems.append(f"{method}: account not found")
            elif not type_allowed_for_method(method, types[account_id]):
                problems.append(f"{method}: a {types[account_id]} account does not suit {method}")
        investment = options.investment.account_id
        if investment is not None:
            if investment not in types:
                problems.append("investment: account not found")
            elif types[investment] != "INVESTMENT":
                problems.append("investment: the account must be an INVESTMENT account")
        if problems:
            raise ImportOptionsError(problems=problems)

    # ---- validate ------------------------------------------------------------------------

    async def validate(self, user: CurrentUser, batch_id: uuid.UUID) -> ImportBatch:
        async with user_transaction(self._session, user.id):
            batch = await self._require(user.id, batch_id, lock=True)
            _require_state(batch, "MAPPED", "VALIDATED")
            rows = await self._repo.rows(batch.id)
            plan = await self._plan(user.id, batch, rows)
            await self._repo.update_rows(
                [
                    {
                        "batch_id": batch.id,
                        "row_number": o.row_number,
                        "status": o.status,
                        "included": o.default_included,
                        "parsed": parsed_json(o.parsed) if o.parsed else None,
                        "errors": [
                            {"code": e.code, "field": e.field, "message": e.message}
                            for e in o.errors
                        ]
                        or None,
                        "duplicate_of": o.duplicate_of,
                        "fingerprint": o.fingerprint,
                    }
                    for o in plan.rows
                ]
            )
            included = {o.row_number for o in plan.rows if o.default_included}
            batch.validation_stats = self._preview(batch, plan, rows, included)
            batch.status = "VALIDATED"
            batch.validated_at = utcnow()
            batch.updated_at = batch.validated_at
            await self._session.flush()
            return batch

    async def set_row_included(
        self, user: CurrentUser, batch_id: uuid.UUID, row_number: int, included: bool
    ) -> ImportRow:
        async with user_transaction(self._session, user.id):
            batch = await self._require(user.id, batch_id, lock=True)
            _require_state(batch, "VALIDATED")
            row = await self._repo.get_row(batch.id, row_number)
            if row is None:
                raise NotFoundError("Row not found")
            if included and row.status == "INVALID":
                raise ImportRowInvalidError()
            if row.included != included:
                row.included = included
                await self._session.flush()
                rows = await self._repo.rows(batch.id)
                plan = await self._plan(user.id, batch, rows)
                chosen = {r.row_number for r in rows if r.included}
                batch.validation_stats = self._preview(batch, plan, rows, chosen)
                batch.updated_at = utcnow()
                await self._session.flush()
            return row

    # ---- commit --------------------------------------------------------------------------

    async def commit(self, user: CurrentUser, batch_id: uuid.UUID) -> ImportBatch:
        try:
            async with user_transaction(self._session, user.id):
                return await self._commit(user, batch_id)
        except ImportReconciliationError as exc:
            # Everything above was rolled back. Record why, so the user sees it.
            async with user_transaction(self._session, user.id):
                batch = await self._require(user.id, batch_id, lock=True)
                batch.status = "FAILED"
                batch.summary = {"error": exc.code, "detail": exc.extra}
                batch.updated_at = utcnow()
            raise

    async def _commit(self, user: CurrentUser, batch_id: uuid.UUID) -> ImportBatch:
        batch = await self._require(user.id, batch_id, lock=True)
        _require_state(batch, "VALIDATED")
        duplicate = await self._repo.committed_batch_with_hash(
            user.id, batch.file_sha256, excluding=batch.id
        )
        if duplicate is not None:
            raise ImportAlreadyCommittedError(existing_batch_id=str(duplicate))
        rows = await self._repo.rows(batch.id)
        plan = await self._plan(user.id, batch, rows)
        changed = [
            o.row_number for o, r in zip(plan.rows, rows, strict=True) if o.status != r.status
        ]
        if changed:
            raise ImportStaleError(rows=changed[:20])
        chosen_numbers = {r.row_number for r in rows if r.included}
        chosen = [o for o in plan.rows if o.row_number in chosen_numbers and o.parsed]
        options = self._options(batch)

        category_ids, created_categories = await self._create_categories(
            user.id, batch, plan, chosen
        )
        trip_ids, created_trips = await self._create_trips(user.id, plan, chosen)
        transactions = []
        for o in chosen:
            p = o.parsed
            assert p is not None
            category_id = None
            if p.category_name:
                category_id = (
                    category_ids.get(("page", p.category_page_id))
                    or category_ids[("name", normalize_text(p.category_name))]
                )
            transactions.append(
                ImportedTransaction(
                    id=uuid7(),
                    type=p.tx_type,
                    amount_paise=p.amount_paise,
                    occurred_on=p.occurred_on,
                    description=p.description,
                    notes=p.notes,
                    category_id=category_id,
                    payment_method=p.payment_method,
                    from_account_id=(
                        options.payment_accounts.get(p.payment_method) if p.payment_method else None
                    ),
                    to_account_id=options.investment_account_id
                    if p.tx_type == "INVESTMENT"
                    else None,
                    trip_id=trip_ids[normalize_text(p.trip_name)] if p.trip_name else None,
                    created_at=p.created_at,
                    import_batch_id=batch.id,
                    import_row_number=o.row_number,
                )
            )
        await self._ledger.insert_imported_in_transaction(user.id, transactions)
        reconciliation = await self._reconcile(user.id, batch, transactions)

        await self._repo.update_rows(
            [
                {"batch_id": batch.id, "row_number": t.import_row_number, "transaction_id": t.id}
                for t in transactions
            ]
        )
        preview = self._preview(batch, plan, rows, chosen_numbers)
        parsed_rows = [o.parsed for o in chosen if o.parsed]
        batch.summary = {
            "imported": len(transactions),
            "skipped": sum(1 for r in rows if not r.included and r.status != "INVALID"),
            "invalid": preview["status_counts"]["INVALID"],
            "duplicates": {
                "likely": preview["status_counts"]["LIKELY_DUPLICATE"],
                "possible": preview["status_counts"]["POSSIBLE_DUPLICATE"],
            },
            "errors": preview["invalid_rows"],
            "by_type": preview["by_type"],
            "by_category": preview["by_category"],
            "by_payment_method": preview["by_payment_method"],
            "total_paise": sum(t.amount_paise for t in transactions),
            "inactive_category_usage": inactive_usage(parsed_rows),
            "reconciliation": reconciliation | {"file": preview["balance"]},
            "created": {
                "categories": [str(i) for i in created_categories],
                "trips": [str(i) for i in created_trips],
            },
        }
        batch.status = "COMMITTED"
        batch.committed_at = utcnow()
        batch.updated_at = batch.committed_at
        try:
            await self._session.flush()
        except IntegrityError as exc:  # another commit of the same file won the race
            raise ImportAlreadyCommittedError() from exc
        return batch

    async def _create_categories(
        self,
        user_id: uuid.UUID,
        batch: ImportBatch,
        plan: ImportPlan,
        chosen: list[Any],
    ) -> tuple[dict[tuple[str, str | None], uuid.UUID], list[uuid.UUID]]:
        """Lookup keys ("page", id) / ("name", normalized) -> category id, plus created ids."""
        lookup: dict[tuple[str, str | None], uuid.UUID] = {}
        for c in await self._categories.list_in_transaction(user_id):
            lookup[("name", normalize_text(c.name))] = c.id
            if c.notion_page_id:
                lookup[("page", c.notion_page_id)] = c.id
        needed = {normalize_text(o.parsed.category_name) for o in chosen if o.parsed.category_name}
        needed |= {normalize_text(n) for n in batch.source_meta.get("extra_categories", [])}
        created = []
        for new in plan.new_categories:
            key = normalize_text(new.name)
            if key not in needed or ("name", key) in lookup:
                continue
            category = await self._categories.create_in_transaction(
                user_id,
                name=new.name,
                kind=new.kind,
                is_active=new.is_active,
                notion_page_id=new.notion_page_id,
            )
            lookup[("name", key)] = category.id
            if new.notion_page_id:
                lookup[("page", new.notion_page_id)] = category.id
            created.append(category.id)
        return lookup, created

    async def _create_trips(
        self, user_id: uuid.UUID, plan: ImportPlan, chosen: list[Any]
    ) -> tuple[dict[str, uuid.UUID], list[uuid.UUID]]:
        lookup = {
            normalize_text(t.name): t.id for t in await self._trips.list_in_transaction(user_id)
        }
        needed = {normalize_text(o.parsed.trip_name) for o in chosen if o.parsed.trip_name}
        created = []
        for name in plan.new_trips:
            key = normalize_text(name)
            if key in needed and key not in lookup:
                trip = await self._trips.create_in_transaction(user_id, name)
                lookup[key] = trip.id
                created.append(trip.id)
        return lookup, created

    async def _reconcile(
        self, user_id: uuid.UUID, batch: ImportBatch, inserted: list[ImportedTransaction]
    ) -> dict[str, Any]:
        """Read the batch back from the ledger and compare with what validation promised."""
        promised = batch.validation_stats["included"] if batch.validation_stats else {}
        expected: Counter[tuple[Any, ...]] = Counter()
        expected_paise: Counter[tuple[Any, ...]] = Counter()
        for t in inserted:
            key = (t.category_id, t.payment_method, t.type)
            expected[key] += 1
            expected_paise[key] += t.amount_paise
        actual: Counter[tuple[Any, ...]] = Counter()
        actual_paise: Counter[tuple[Any, ...]] = Counter()
        for row in await self._repo.batch_totals(user_id, batch.id):
            key = (row["category_id"], row["payment_method"], row["type"])
            actual[key] = int(row["count"])
            actual_paise[key] = int(row["total"])
        ledger = {"count": sum(actual.values()), "total_paise": sum(actual_paise.values())}
        result = {
            "validated": {
                "count": promised.get("count"),
                "total_paise": promised.get("total_paise"),
            },
            "ledger": ledger,
        }
        if expected != actual or expected_paise != actual_paise or ledger != result["validated"]:
            raise ImportReconciliationError(validated=result["validated"], ledger=ledger)
        return result | {"matches": True}

    # ---- rollback and export -------------------------------------------------------------

    async def rollback(self, user: CurrentUser, batch_id: uuid.UUID) -> ImportBatch:
        async with user_transaction(self._session, user.id):
            batch = await self._require(user.id, batch_id, lock=True)
            _require_state(batch, "COMMITTED")
            if await self._repo.has_external_refunds(user.id, batch.id):
                raise ImportHasDependentsError()
            removed = await self._ledger.tombstone_import_batch_in_transaction(user.id, batch.id)
            created = (batch.summary or {}).get("created", {})
            categories = [
                c
                for c in created.get("categories", [])
                if await self._categories.delete_if_unused_in_transaction(user.id, uuid.UUID(c))
            ]
            trips = [
                t
                for t in created.get("trips", [])
                if await self._trips.delete_if_unused_in_transaction(user.id, uuid.UUID(t))
            ]
            now = utcnow()
            batch.summary = (batch.summary or {}) | {
                "rolled_back": {
                    "transactions": removed,
                    "categories_removed": categories,
                    "trips_removed": trips,
                    "at": now.isoformat(),
                }
            }
            batch.status = "ROLLED_BACK"
            batch.rolled_back_at = now
            batch.updated_at = now
            await self._session.flush()
            return batch

    async def export_csv(self, user: CurrentUser, batch_id: uuid.UUID) -> tuple[ImportBatch, str]:
        async with user_transaction(self._session, user.id):
            batch = await self._require(user.id, batch_id)
            _require_state(batch, "COMMITTED", "ROLLED_BACK")
            rows = await self._repo.export_rows(user.id, batch.id)
        zone = ZoneInfo(self._options(batch).timezone)

        def created(value: Any) -> str:
            local = value.astimezone(zone)
            hour = local.hour % 12 or 12
            meridiem = "AM" if local.hour < 12 else "PM"
            return f"{local:%B} {local.day}, {local.year} {hour}:{local.minute:02d} {meridiem}"

        lines = [
            [
                f"{r['occurred_on']:%B} {r['occurred_on'].day}, {r['occurred_on'].year}",
                r["description"],
                r["category"] or "",
                f"₹{r['amount_paise'] // 100:,}.{r['amount_paise'] % 100:02d}",
                r["notes"] or "",
                created(r["created_at"]),
                _METHOD_LABEL.get(r["payment_method"] or "", ""),
                r["trip"] or "",
                r["type"],
                "yes" if r["deleted_at"] else "no",
            ]
            for r in rows
        ]
        return batch, write_csv(EXPORT_HEADERS, lines)

    # ---- helpers -------------------------------------------------------------------------

    async def _require(
        self, user_id: uuid.UUID, batch_id: uuid.UUID, *, lock: bool = False
    ) -> ImportBatch:
        batch = await self._repo.get_batch(user_id, batch_id, lock=lock)
        if batch is None:
            raise NotFoundError("Import not found")
        return batch

    @staticmethod
    def _options(batch: ImportBatch) -> ImportOptions:
        o = ImportOptionsIn.model_validate(batch.options)
        return ImportOptions(
            payment_accounts=o.payment_accounts.model_dump(),
            investment_enabled=o.investment.enabled,
            investment_category_names=tuple(o.investment.category_names),
            investment_account_id=o.investment.account_id,
            timezone=o.timezone,
            inactive_categories=tuple(o.inactive_categories),
        )

    async def _plan(
        self, user_id: uuid.UUID, batch: ImportBatch, rows: list[ImportRow]
    ) -> ImportPlan:
        categories = await self._categories.list_in_transaction(user_id)
        trips = await self._trips.list_in_transaction(user_id)
        existing = await self._repo.existing_keys(user_id)
        context = PlanContext(
            categories=[
                ExistingCategory(c.id, c.name, c.kind, c.is_active, c.notion_page_id)
                for c in categories
            ],
            trip_names={normalize_text(t.name) for t in trips},
            existing_keys={
                duplicate_key(
                    e.occurred_on, e.description, e.amount_paise, e.category, e.payment_method
                )
                for e in existing
            },
        )
        return plan_import(
            batch.source_meta["headers"],
            [list(r.raw) for r in rows],
            batch.column_mapping,
            self._options(batch),
            context,
            batch.source_meta.get("extra_categories", []),
        )

    def _preview(
        self, batch: ImportBatch, plan: ImportPlan, rows: list[ImportRow], included: set[int]
    ) -> dict[str, Any]:
        headers = batch.source_meta["headers"]
        mapping = batch.column_mapping
        raw_rows = [list(r.raw) for r in rows]
        amount_header = mapping.get("amount")
        amount_index = headers.index(amount_header) if amount_header in headers else None
        raw = raw_statistics(headers, raw_rows, mapping)
        return preview_of(plan, included, raw, raw_rows, amount_index)
