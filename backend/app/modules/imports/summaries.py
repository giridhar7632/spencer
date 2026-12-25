"""The preview shown before an import and the summary stored after it. Pure functions."""

from collections import Counter, defaultdict
from typing import Any

from app.modules.imports.planner import ImportPlan, ParsedRow, RowOutcome, loose_paise

MAX_LISTED = 100


def parsed_json(p: ParsedRow) -> dict[str, Any]:
    return {
        "occurred_on": p.occurred_on.isoformat(),
        "description": p.description,
        "amount_paise": p.amount_paise,
        "notes": p.notes,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "payment_method": p.payment_method,
        "category": p.category_name,
        "category_page_id": p.category_page_id,
        "trip": p.trip_name,
        "type": p.tx_type,
        "category_is_active": p.category_is_active,
    }


def _totals(rows: list[ParsedRow]) -> dict[str, Any]:
    return {"count": len(rows), "total_paise": sum(r.amount_paise for r in rows)}


def _grouped(rows: list[ParsedRow], key: str) -> list[dict[str, Any]]:
    groups: dict[str | None, list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        value = getattr(r, key)
        groups[value][0] += 1
        groups[value][1] += r.amount_paise
    label = "category" if key == "category_name" else key
    items = [
        {
            label: k if k is not None else ("UNKNOWN" if key == "payment_method" else None),
            "count": c,
            "total_paise": t,
        }
        for k, (c, t) in groups.items()
    ]
    return sorted(items, key=lambda i: (-i["total_paise"], str(i[label])))


def inactive_usage(rows: list[ParsedRow]) -> list[dict[str, Any]]:
    """Inactive (history-only) categories that appear, with the dates they were used."""
    usage: dict[str, list[Any]] = {}
    for r in rows:
        if r.category_name and not r.category_is_active:
            entry = usage.setdefault(r.category_name, [0, r.occurred_on, r.occurred_on])
            entry[0] += 1
            entry[1] = min(entry[1], r.occurred_on)
            entry[2] = max(entry[2], r.occurred_on)
    return [
        {"category": name, "count": c, "first_date": a.isoformat(), "last_date": b.isoformat()}
        for name, (c, a, b) in sorted(usage.items())
    ]


def _errors(outcomes: list[RowOutcome]) -> list[dict[str, Any]]:
    return [
        {
            "row_number": o.row_number,
            "errors": [{"code": e.code, "field": e.field, "message": e.message} for e in o.errors],
        }
        for o in outcomes
        if o.status == "INVALID"
    ][:MAX_LISTED]


def preview_of(
    plan: ImportPlan,
    included: set[int],
    raw: dict[str, Any],
    raw_rows: list[list[str]],
    amount_index: int | None,
) -> dict[str, Any]:
    chosen = [o.parsed for o in plan.rows if o.row_number in included and o.parsed]
    statuses = Counter(o.status for o in plan.rows)
    return {
        "status_counts": {
            s: statuses.get(s, 0)
            for s in ("VALID", "POSSIBLE_DUPLICATE", "LIKELY_DUPLICATE", "INVALID")
        },
        "included": _totals(chosen),
        "by_type": {
            t: _totals([r for r in chosen if r.tx_type == t]) for t in ("EXPENSE", "INVESTMENT")
        },
        "by_category": _grouped(chosen, "category_name"),
        "by_payment_method": _grouped(chosen, "payment_method"),
        "rows_without_payment_method": sum(1 for r in chosen if r.payment_method is None),
        "categories_to_create": [
            {"name": c.name, "kind": c.kind, "is_active": c.is_active} for c in plan.new_categories
        ],
        "trips_to_create": plan.new_trips,
        "inactive_category_usage": inactive_usage(chosen),
        "invalid_rows": _errors(plan.rows),
        "duplicates": {
            "likely": [
                {"row_number": o.row_number, "duplicate_of": o.duplicate_of}
                for o in plan.rows
                if o.status == "LIKELY_DUPLICATE"
            ][:MAX_LISTED],
            "possible": [
                {"row_number": o.row_number, "duplicate_of": o.duplicate_of}
                for o in plan.rows
                if o.status == "POSSIBLE_DUPLICATE"
            ][:MAX_LISTED],
        },
        "raw": raw,
        "balance": balance(plan, included, raw, raw_rows, amount_index),
    }


def balance(
    plan: ImportPlan,
    included: set[int],
    raw: dict[str, Any],
    raw_rows: list[list[str]],
    amount_index: int | None,
) -> dict[str, Any]:
    """Every rupee in the file is accounted for: imported + left out + unreadable rows."""
    imported = [o.parsed for o in plan.rows if o.row_number in included and o.parsed]
    left_out = [o.parsed for o in plan.rows if o.row_number not in included and o.parsed]
    invalid_paise = 0
    for o in plan.rows:
        if o.status == "INVALID" and amount_index is not None:
            cells = raw_rows[o.row_number - 1]
            if amount_index < len(cells):
                invalid_paise += loose_paise(cells[amount_index]) or 0
    accounted = (
        sum(r.amount_paise for r in imported)
        + sum(r.amount_paise for r in left_out)
        + invalid_paise
    )
    return {
        "file_total_paise": raw["total_paise"],
        "imported": _totals(imported),
        "left_out": _totals(left_out),
        "invalid": {
            "count": sum(1 for o in plan.rows if o.status == "INVALID"),
            "total_paise": invalid_paise,
        },
        "balanced": accounted == raw["total_paise"],
    }
