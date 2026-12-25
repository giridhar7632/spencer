"""Decides what happens to every row of a Notion import. Pure: no database, no web framework.

`plan_import` is run twice: at validation (to build the preview) and again at commit, against
fresh data. If the two runs disagree, the commit stops and asks for a re-validation.
"""

import hashlib
import json
import re
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal

from app.modules.imports.parsers import (
    ParseError,
    Relation,
    normalize_text,
    parse_inr,
    parse_notion_date,
    parse_notion_datetime,
    parse_notion_relation,
    parse_payment_method,
)

# Targets a CSV column can be mapped to. Receipts are deliberately not imported.
TARGETS = (
    "occurred_on",
    "description",
    "amount",
    "category",
    "notes",
    "created_at",
    "payment_method",
    "trip",
)
REQUIRED_TARGETS = ("occurred_on", "description", "amount")
_ALIASES: dict[str, tuple[str, ...]] = {
    "occurred_on": ("date",),
    "description": ("name", "title", "description"),
    "amount": ("amount", "price", "cost"),
    "category": ("category", "categories"),
    "notes": ("notes", "note"),
    "created_at": ("created", "created time", "created at"),
    "payment_method": ("payment method", "payment", "method"),
    "trip": ("trip", "trips"),
}
MAX_DESCRIPTION = 200
MAX_NOTES = 2000

RowStatus = Literal["VALID", "INVALID", "LIKELY_DUPLICATE", "POSSIBLE_DUPLICATE"]


@dataclass(frozen=True, slots=True)
class RowError:
    code: str
    field: str
    message: str


@dataclass(frozen=True, slots=True)
class ExistingCategory:
    id: uuid.UUID
    name: str
    kind: str
    is_active: bool
    notion_page_id: str | None


@dataclass(frozen=True, slots=True)
class ImportOptions:
    payment_accounts: dict[str, uuid.UUID | None]  # UPI/CARD/CASH -> account
    investment_enabled: bool
    investment_category_names: tuple[str, ...]
    investment_account_id: uuid.UUID | None
    timezone: str
    inactive_categories: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PlanContext:
    categories: list[ExistingCategory]
    trip_names: set[str]  # normalized names of existing trips
    existing_keys: set[tuple[str, ...]]  # duplicate keys of transactions already in the ledger


@dataclass(slots=True)
class ParsedRow:
    occurred_on: date
    description: str
    amount_paise: int
    notes: str | None
    created_at: datetime | None
    payment_method: str | None
    category_name: str | None
    category_page_id: str | None
    trip_name: str | None
    tx_type: str = "EXPENSE"
    category_kind: str | None = None
    category_is_active: bool = True


@dataclass(slots=True)
class RowOutcome:
    row_number: int  # 1-based data row (the header is row 0)
    fingerprint: str
    status: RowStatus
    errors: list[RowError]
    parsed: ParsedRow | None
    duplicate_of: int | None = None

    @property
    def default_included(self) -> bool:
        return self.status in ("VALID", "POSSIBLE_DUPLICATE")


@dataclass(frozen=True, slots=True)
class NewCategory:
    name: str
    kind: str
    is_active: bool
    notion_page_id: str | None


@dataclass
class ImportPlan:
    rows: list[RowOutcome]
    new_categories: list[NewCategory] = field(default_factory=list)
    new_trips: list[str] = field(default_factory=list)


# ---- mapping -----------------------------------------------------------------------------------


def suggest_mapping(headers: list[str]) -> dict[str, str | None]:
    by_lower = {h.lower(): h for h in headers if h}
    return {
        target: next((by_lower[a] for a in _ALIASES[target] if a in by_lower), None)
        for target in TARGETS
    }


def mapping_problems(mapping: dict[str, str | None], headers: list[str]) -> list[str]:
    problems = [f"unknown target {t!r}" for t in mapping if t not in TARGETS]
    problems += [f"{t} must be mapped to a column" for t in REQUIRED_TARGETS if not mapping.get(t)]
    used = [h for h in mapping.values() if h]
    problems += [f"column {h!r} is not in the file" for h in used if h not in headers]
    problems += [f"column {h!r} is mapped twice" for h, n in Counter(used).items() if n > 1]
    return problems


# ---- the plan ----------------------------------------------------------------------------------


def fingerprint(cells: list[str]) -> str:
    return hashlib.sha256(json.dumps(cells, ensure_ascii=False).encode()).hexdigest()


def duplicate_key(
    occurred_on: date,
    description: str,
    amount_paise: int,
    category_name: str | None,
    payment_method: str | None,
) -> tuple[str, ...]:
    return (
        occurred_on.isoformat(),
        normalize_text(description),
        str(amount_paise),
        normalize_text(category_name or ""),
        payment_method or "",
    )


def _attempt[T](errors: list[RowError], target: str, parse: Callable[[], T]) -> T | None:
    try:
        return parse()
    except ParseError as exc:
        errors.append(RowError(exc.code, target, exc.message))
        return None


class _Categories:
    """Resolves a category name against what exists, and remembers what must be created."""

    def __init__(self, options: ImportOptions, existing: list[ExistingCategory]) -> None:
        self._by_page = {c.notion_page_id: c for c in existing if c.notion_page_id}
        self._by_name = {normalize_text(c.name): c for c in existing}
        self._investment_names = {normalize_text(n) for n in options.investment_category_names}
        self._inactive = {normalize_text(n) for n in options.inactive_categories}
        self._investment_enabled = options.investment_enabled
        self.new: dict[str, NewCategory] = {}

    def exists(self, name: str) -> bool:
        return normalize_text(name) in self._by_name

    def is_investment_name(self, name: str) -> bool:
        return normalize_text(name) in self._investment_names

    def resolve(self, relation: Relation) -> tuple[str, bool]:
        """(kind, is_active) of the category this name maps to, registering it if new."""
        existing = self._by_page.get(relation.page_id) if relation.page_id else None
        existing = existing or self._by_name.get(normalize_text(relation.name))
        if existing is not None:
            return existing.kind, existing.is_active
        key = normalize_text(relation.name)
        if key not in self.new:
            wants_investment = self._investment_enabled and key in self._investment_names
            self.new[key] = NewCategory(
                relation.name,
                "INVESTMENT" if wants_investment else "EXPENSE",
                key not in self._inactive,
                relation.page_id,
            )
        new = self.new[key]
        return new.kind, new.is_active


def _check_category(
    errors: list[RowError], options: ImportOptions, cats: _Categories, relation: Relation
) -> tuple[str, str, bool]:
    """(transaction type, category kind, category active) for a row's category."""
    kind, active = cats.resolve(relation)
    wants_investment = kind == "INVESTMENT" or cats.is_investment_name(relation.name)
    if options.investment_enabled and wants_investment:
        if kind != "INVESTMENT":
            message = f"{relation.name!r} exists as an expense category"
            errors.append(RowError("CATEGORY_KIND_MISMATCH", "category", message))
        if options.investment_account_id is None:
            message = "choose the investment account for investment rows"
            errors.append(RowError("INVESTMENT_ACCOUNT_REQUIRED", "category", message))
        return "INVESTMENT", kind, active
    if kind == "INVESTMENT":
        message = f"{relation.name!r} is an investment category; turn on investment import"
        errors.append(RowError("CATEGORY_KIND_MISMATCH", "category", message))
    return "EXPENSE", kind, active


def plan_import(
    headers: list[str],
    raw_rows: list[list[str]],
    mapping: dict[str, str | None],
    options: ImportOptions,
    context: PlanContext,
    extra_category_names: list[str] | None = None,
) -> ImportPlan:
    index = {t: headers.index(h) for t, h in mapping.items() if h}
    cats = _Categories(options, context.categories)
    outcomes: list[RowOutcome] = []
    new_trips: dict[str, str] = {}

    for number, cells in enumerate(raw_rows, start=1):
        errors: list[RowError] = []
        outcome = RowOutcome(number, fingerprint(cells), "VALID", errors, None)
        outcomes.append(outcome)
        if len(cells) != len(headers):
            message = f"row has {len(cells)} cells, expected {len(headers)}"
            errors.append(RowError("COLUMN_COUNT", "row", message))
            outcome.status = "INVALID"
            continue

        def cell(target: str, cells: list[str] = cells) -> str:
            return cells[index[target]] if target in index else ""

        occurred_on = _attempt(
            errors, "occurred_on", lambda: parse_notion_date(cell("occurred_on"))
        )
        amount = _attempt(errors, "amount", lambda: parse_inr(cell("amount")))
        method = _attempt(
            errors, "payment_method", lambda: parse_payment_method(cell("payment_method"))
        )
        category = _attempt(errors, "category", lambda: parse_notion_relation(cell("category")))
        trip = _attempt(errors, "trip", lambda: parse_notion_relation(cell("trip")))
        created_at = None
        if cell("created_at").strip():
            created_at = _attempt(
                errors,
                "created_at",
                lambda: parse_notion_datetime(cell("created_at"), options.timezone),
            )
        description = cell("description").strip()
        notes = cell("notes").strip() or None
        if not description:
            errors.append(RowError("DESCRIPTION_MISSING", "description", "the row has no name"))
        elif len(description) > MAX_DESCRIPTION:
            message = "name is longer than 200 characters"
            errors.append(RowError("DESCRIPTION_TOO_LONG", "description", message))
        if notes and len(notes) > MAX_NOTES:
            message = "notes are longer than 2000 characters"
            errors.append(RowError("NOTES_TOO_LONG", "notes", message))

        tx_type, kind, active = "EXPENSE", None, True
        if category is not None:
            tx_type, kind, active = _check_category(errors, options, cats, category)
        if method is not None and options.payment_accounts.get(method) is None:
            message = f"no account chosen for {method}"
            errors.append(RowError("PAYMENT_ACCOUNT_MISSING", "payment_method", message))
        if trip is not None and normalize_text(trip.name) not in context.trip_names:
            new_trips.setdefault(normalize_text(trip.name), trip.name)

        if errors or occurred_on is None or amount is None:
            outcome.status = "INVALID"
            continue
        outcome.parsed = ParsedRow(
            occurred_on=occurred_on,
            description=description,
            amount_paise=amount,
            notes=notes,
            created_at=created_at,
            payment_method=method,
            category_name=category.name if category else None,
            category_page_id=category.page_id if category else None,
            trip_name=trip.name if trip else None,
            tx_type=tx_type,
            category_kind=kind,
            category_is_active=active,
        )

    _mark_duplicates(outcomes, context.existing_keys)

    for name in extra_category_names or []:
        if not cats.exists(name):
            cats.resolve(Relation(name, None))
    # Create only what valid rows use, plus anything listed in the categories file.
    used = {
        normalize_text(o.parsed.category_name)
        for o in outcomes
        if o.parsed is not None and o.parsed.category_name and o.status != "INVALID"
    }
    used |= {normalize_text(n) for n in extra_category_names or []}
    used_trips = {
        normalize_text(o.parsed.trip_name)
        for o in outcomes
        if o.parsed is not None and o.parsed.trip_name and o.status != "INVALID"
    }
    return ImportPlan(
        rows=outcomes,
        new_categories=[c for k, c in cats.new.items() if k in used],
        new_trips=[name for k, name in new_trips.items() if k in used_trips],
    )


def _mark_duplicates(outcomes: list[RowOutcome], existing_keys: set[tuple[str, ...]]) -> None:
    first_seen: dict[str, int] = {}
    for o in outcomes:
        if o.fingerprint in first_seen:
            # Identical in every column, including Created: almost certainly exported twice.
            if o.status == "VALID":
                o.status = "LIKELY_DUPLICATE"
                o.duplicate_of = first_seen[o.fingerprint]
        else:
            first_seen[o.fingerprint] = o.row_number

    groups: dict[tuple[str, ...], list[RowOutcome]] = defaultdict(list)
    for o in outcomes:
        if o.status == "VALID" and o.parsed is not None:
            p = o.parsed
            key = duplicate_key(
                p.occurred_on, p.description, p.amount_paise, p.category_name, p.payment_method
            )
            groups[key].append(o)
    for key, rows in groups.items():
        # Same day, name, amount, category and method but a different Created time. Often real
        # (two snacks on one day), so these are imported by default and only flagged.
        if len(rows) > 1 or key in existing_keys:
            for o in rows:
                o.status = "POSSIBLE_DUPLICATE"
                o.duplicate_of = rows[0].row_number if o is not rows[0] else None


# ---- raw statistics (deliberately independent of the parsers above) ---------------------------

_LOOSE_AMOUNT = re.compile(r"[^0-9.]")


def loose_paise(text: str) -> int | None:
    cleaned = _LOOSE_AMOUNT.sub("", text)
    try:
        return int((Decimal(cleaned) * 100).to_integral_value()) if cleaned else None
    except InvalidOperation:
        return None


def raw_statistics(
    headers: list[str], raw_rows: list[list[str]], mapping: dict[str, str | None]
) -> dict[str, object]:
    """Counts and totals read straight from the file, before any row is interpreted.

    Used as the 'before' side of the import reconciliation, so it intentionally does not reuse
    the strict parsers.
    """

    def column(target: str) -> int | None:
        header = mapping.get(target)
        return headers.index(header) if header in headers else None

    amount_i, category_i = column("amount"), column("category")
    method_i = column("payment_method")
    total, unreadable = 0, 0
    by_category: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    by_method: Counter[str] = Counter()
    for cells in raw_rows:
        amount = (
            loose_paise(cells[amount_i]) if amount_i is not None and amount_i < len(cells) else None
        )
        if amount is None:
            unreadable += 1
        else:
            total += amount
        name = ""
        if category_i is not None and category_i < len(cells):
            name = cells[category_i].split(" (http")[0].strip()
        by_category[name][0] += 1
        by_category[name][1] += amount or 0
        method = cells[method_i].strip() if method_i is not None and method_i < len(cells) else ""
        by_method[method] += 1
    return {
        "row_count": len(raw_rows),
        "total_paise": total,
        "unreadable_amounts": unreadable,
        "by_category": [
            {"name": name or None, "count": c, "total_paise": t}
            for name, (c, t) in sorted(by_category.items(), key=lambda kv: (-kv[1][1], kv[0]))
        ],
        "by_payment_method": [
            {"value": value or None, "count": n} for value, n in sorted(by_method.items())
        ],
    }
