import uuid
from pathlib import Path

import pytest

from app.modules.imports.csv_io import read_csv
from app.modules.imports.planner import (
    ExistingCategory,
    ImportOptions,
    PlanContext,
    duplicate_key,
    mapping_problems,
    plan_import,
    raw_statistics,
    suggest_mapping,
)

SAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "notion" / "sample_expenses.csv"
BANK, CARD, CASH, INV = (uuid.UUID(int=i) for i in range(1, 5))


def options(**kw: object) -> ImportOptions:
    base: dict[str, object] = {
        "payment_accounts": {"UPI": BANK, "CARD": CARD, "CASH": CASH},
        "investment_enabled": True,
        "investment_category_names": ("Investment",),
        "investment_account_id": INV,
        "timezone": "Asia/Kolkata",
        "inactive_categories": ("Flat", "Home"),
    }
    base.update(kw)
    return ImportOptions(**base)  # type: ignore[arg-type]


EMPTY = PlanContext(categories=[], trip_names=set(), existing_keys=set())
HEADERS = [
    "Date",
    "Name",
    "Category",
    "Amount",
    "Notes",
    "Receipt",
    "Created",
    "Payment Method",
    "Trip",
]


def row(
    name: str = "tea",
    amount: str = "₹20.00",
    day: str = "August 1, 2025",
    category: str = "Food",
    method: str = "UPI",
    created: str = "August 1, 2025 9:00 AM",
    trip: str = "",
    notes: str = "",
) -> list[str]:
    return [day, name, category, amount, notes, "", created, method, trip]


def plan(rows: list[list[str]], context: PlanContext = EMPTY, **kw: object):  # type: ignore[no-untyped-def]
    return plan_import(HEADERS, rows, suggest_mapping(HEADERS), options(**kw), context)


# ---- the user's real sample --------------------------------------------------------------------


def test_sample_file_plans_cleanly() -> None:
    parsed = read_csv(SAMPLE.read_bytes())
    mapping = suggest_mapping(parsed.headers)
    assert mapping == {
        "occurred_on": "Date",
        "description": "Name",
        "amount": "Amount",
        "category": "Category",
        "notes": "Notes",
        "created_at": "Created",
        "payment_method": "Payment Method",
        "trip": "Trip",
    }
    result = plan_import(parsed.headers, parsed.rows, mapping, options(), EMPTY)
    assert len(result.rows) == 19
    assert {r.status for r in result.rows} == {"VALID"}
    assert sum(r.parsed.amount_paise for r in result.rows if r.parsed) == 2_825_100  # ₹28,251.00
    by_number = {r.row_number: r.parsed for r in result.rows}
    assert by_number[3].amount_paise == 151_500 and by_number[3].payment_method == "CASH"  # type: ignore[union-attr]
    assert by_number[3].notes == "consultation 410 + medicines 1105"  # type: ignore[union-attr]
    assert by_number[5].amount_paise == 973_900 and by_number[5].trip_name == "Mysore"  # type: ignore[union-attr]
    assert by_number[6].notes == "total 312, got 90 as refund"  # copied verbatim, never parsed
    assert {(c.name, c.kind, c.is_active) for c in result.new_categories} == {
        ("Food", "EXPENSE", True),
        ("Bills & Utilities", "EXPENSE", True),
        ("Travel", "EXPENSE", True),
        ("Shopping", "EXPENSE", True),
        ("Home", "EXPENSE", False),  # history only
        ("Transport", "EXPENSE", True),
    }
    food = next(c for c in result.new_categories if c.name == "Food")
    assert food.notion_page_id == "075728dc13764f6081939f7fecb9b8b2"
    assert result.new_trips == ["Mysore"]
    assert all(r.parsed.tx_type == "EXPENSE" for r in result.rows if r.parsed)


def test_sample_raw_statistics_are_independent_and_agree() -> None:
    parsed = read_csv(SAMPLE.read_bytes())
    stats = raw_statistics(parsed.headers, parsed.rows, suggest_mapping(parsed.headers))
    assert (stats["row_count"], stats["total_paise"], stats["unreadable_amounts"]) == (
        19,
        2_825_100,
        0,
    )
    by_cat = {c["name"]: (c["count"], c["total_paise"]) for c in stats["by_category"]}  # type: ignore[attr-defined]
    assert by_cat["Bills & Utilities"] == (9, 1_403_800)
    assert by_cat["Home"] == (1, 40_000)
    by_method = {m["value"]: m["count"] for m in stats["by_payment_method"]}  # type: ignore[attr-defined]
    assert by_method == {"UPI": 8, "Cash": 7, "Card": 4}


# ---- mapping -----------------------------------------------------------------------------------


def test_mapping_problems() -> None:
    assert mapping_problems(suggest_mapping(HEADERS), HEADERS) == []
    problems = mapping_problems(
        {"occurred_on": "Date", "description": "Date", "amount": "Nope", "bogus": "Name"}, HEADERS
    )
    assert "unknown target 'bogus'" in problems
    assert "column 'Nope' is not in the file" in problems
    assert "column 'Date' is mapped twice" in problems
    assert mapping_problems({}, HEADERS) == [
        "occurred_on must be mapped to a column",
        "description must be mapped to a column",
        "amount must be mapped to a column",
    ]


def test_receipt_column_is_never_suggested() -> None:
    assert "Receipt" not in suggest_mapping(HEADERS).values()


# ---- rules -------------------------------------------------------------------------------------


def test_blank_payment_method_stays_unknown() -> None:
    result = plan([row(method="")])
    assert result.rows[0].status == "VALID"
    assert result.rows[0].parsed.payment_method is None  # type: ignore[union-attr]


def test_row_errors_are_collected_not_guessed() -> None:
    result = plan([row(name="", amount="-₹5", method="GPay", day="Aug 40, 2025")])
    r = result.rows[0]
    assert r.status == "INVALID"
    assert {e.code for e in r.errors} == {
        "DATE_INVALID",
        "AMOUNT_NOT_POSITIVE",
        "PAYMENT_METHOD_INVALID",
        "DESCRIPTION_MISSING",
    }
    assert r.parsed is None


def test_row_with_wrong_number_of_cells() -> None:
    result = plan([["August 1, 2025", "tea"]])
    assert (result.rows[0].status, result.rows[0].errors[0].code) == ("INVALID", "COLUMN_COUNT")


def test_method_without_a_chosen_account() -> None:
    result = plan([row(method="Card")], payment_accounts={"UPI": BANK, "CARD": None, "CASH": CASH})
    assert result.rows[0].errors[0].code == "PAYMENT_ACCOUNT_MISSING"


def test_missing_created_is_fine() -> None:
    assert plan([row(created="")]).rows[0].parsed.created_at is None  # type: ignore[union-attr]


def test_investment_rows_become_investments() -> None:
    result = plan([row(category="Investment", amount="₹5,000.00")])
    assert result.rows[0].parsed.tx_type == "INVESTMENT"  # type: ignore[union-attr]
    assert [(c.name, c.kind) for c in result.new_categories] == [("Investment", "INVESTMENT")]


def test_investment_toggle_off_imports_them_as_expenses() -> None:
    result = plan([row(category="Investment")], investment_enabled=False)
    assert result.rows[0].parsed.tx_type == "EXPENSE"  # type: ignore[union-attr]
    assert [(c.name, c.kind) for c in result.new_categories] == [("Investment", "EXPENSE")]


def test_investment_needs_an_account() -> None:
    result = plan([row(category="Investment")], investment_account_id=None)
    assert result.rows[0].errors[0].code == "INVESTMENT_ACCOUNT_REQUIRED"


def test_existing_investment_category_with_toggle_off_is_an_error() -> None:
    existing = [ExistingCategory(uuid.uuid4(), "Investment", "INVESTMENT", True, None)]
    context = PlanContext(existing, set(), set())
    result = plan([row(category="investment")], context, investment_enabled=False)
    assert result.rows[0].errors[0].code == "CATEGORY_KIND_MISMATCH"


def test_existing_categories_match_by_page_id_then_name_including_inactive() -> None:
    home = ExistingCategory(uuid.uuid4(), "Home", "EXPENSE", False, None)
    renamed = ExistingCategory(
        uuid.uuid4(), "Groceries", "EXPENSE", True, "075728dc13764f6081939f7fecb9b8b2"
    )
    context = PlanContext([home, renamed], set(), set())
    result = plan(
        [
            row(category="HOME"),
            row(category="Food (https://app.notion.com/p/Food-075728dc13764f6081939f7fecb9b8b2)"),
        ],
        context,
    )
    assert result.new_categories == []  # both matched
    assert result.rows[0].parsed.category_is_active is False  # type: ignore[union-attr]


def test_existing_trips_are_reused() -> None:
    result = plan([row(trip="mysore")], PlanContext([], {"mysore"}, set()))
    assert result.new_trips == []


def test_invalid_rows_do_not_create_categories_or_trips() -> None:
    result = plan([row(category="Gifts", trip="Goa", amount="abc")])
    assert (result.new_categories, result.new_trips) == ([], [])


# ---- duplicates --------------------------------------------------------------------------------


def test_identical_rows_are_likely_duplicates() -> None:
    result = plan([row(), row(), row(name="other")])
    statuses = [(r.status, r.duplicate_of) for r in result.rows]
    assert statuses == [("VALID", None), ("LIKELY_DUPLICATE", 1), ("VALID", None)]
    assert [r.default_included for r in result.rows] == [True, False, True]


def test_same_details_different_created_are_possible_duplicates() -> None:
    first = row(name="Pani Poori", created="August 1, 2025 9:00 AM")
    second = row(name="pani  poori", created="August 1, 2025 6:00 PM")
    result = plan([first, second])
    assert [r.status for r in result.rows] == ["POSSIBLE_DUPLICATE", "POSSIBLE_DUPLICATE"]
    assert [r.default_included for r in result.rows] == [True, True]  # imported, only flagged


def test_rows_already_in_the_ledger_are_possible_duplicates() -> None:
    from datetime import date

    key = duplicate_key(date(2025, 8, 1), "Tea", 2_000, "food", "UPI")
    result = plan([row()], PlanContext([], set(), {key}))
    assert result.rows[0].status == "POSSIBLE_DUPLICATE"


def test_invalid_rows_are_never_marked_duplicate() -> None:
    result = plan([row(amount="x"), row(amount="x")])
    assert [r.status for r in result.rows] == ["INVALID", "INVALID"]


@pytest.mark.parametrize("extra", [["Flat", "Food"], ["flat"]])
def test_categories_file_adds_unused_categories(extra: list[str]) -> None:
    result = plan_import(HEADERS, [row()], suggest_mapping(HEADERS), options(), EMPTY, extra)
    names = {(c.name.lower(), c.is_active) for c in result.new_categories}
    assert ("flat", False) in names
    assert ("food", True) in names
