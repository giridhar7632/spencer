from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.modules.imports.csv_io import CsvFileError, escape_cell, read_category_names, read_csv
from app.modules.imports.parsers import (
    ParseError,
    Relation,
    parse_inr,
    parse_notion_date,
    parse_notion_datetime,
    parse_notion_relation,
    parse_payment_method,
)

# ---- dates -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("August 1, 2025", date(2025, 8, 1)),
        ("August 17, 2025", date(2025, 8, 17)),
        ("  December 31, 2024 ", date(2024, 12, 31)),
        ("Aug 5, 2025", date(2025, 8, 5)),
        ("Sept 5, 2025", None),
        ("february 29, 2024", date(2024, 2, 29)),
        ("2025-08-17", date(2025, 8, 17)),
    ],
)
def test_parse_notion_date(text: str, expected: date | None) -> None:
    if expected is None:
        with pytest.raises(ParseError):
            parse_notion_date(text)
    else:
        assert parse_notion_date(text) == expected


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("", "DATE_INVALID"),
        ("17/08/2025", "DATE_INVALID"),
        ("Smarch 1, 2025", "DATE_INVALID"),
        ("February 29, 2025", "DATE_INVALID"),
        ("August 1, 2025 → August 3, 2025", "DATE_RANGE"),
    ],
)
def test_bad_dates(text: str, code: str) -> None:
    with pytest.raises(ParseError) as info:
        parse_notion_date(text)
    assert info.value.code == code


@given(st.dates(min_value=date(1990, 1, 1), max_value=date(2100, 12, 31)))
def test_long_date_round_trip(day: date) -> None:
    assert parse_notion_date(f"{day:%B} {day.day}, {day.year}") == day


# ---- created time ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("August 17, 2025 11:33 AM", datetime(2025, 8, 17, 6, 3, tzinfo=UTC)),
        ("August 15, 2025 1:02 PM", datetime(2025, 8, 15, 7, 32, tzinfo=UTC)),
        ("August 12, 2025 12:59 PM", datetime(2025, 8, 12, 7, 29, tzinfo=UTC)),
        ("August 12, 2025 12:05 AM", datetime(2025, 8, 11, 18, 35, tzinfo=UTC)),  # previous UTC day
        ("August 12, 2025 18:30", datetime(2025, 8, 12, 13, 0, tzinfo=UTC)),
    ],
)
def test_created_is_read_in_india_time_and_stored_in_utc(text: str, expected: datetime) -> None:
    assert parse_notion_datetime(text, "Asia/Kolkata") == expected


def test_created_respects_another_timezone() -> None:
    assert parse_notion_datetime("August 17, 2025 11:33 AM", "UTC") == datetime(
        2025, 8, 17, 11, 33, tzinfo=UTC
    )


@pytest.mark.parametrize(
    "text", ["August 17, 2025", "August 17, 2025 13:33 PM", "August 17, 2025 11:60 AM", "11:33 AM"]
)
def test_bad_created(text: str) -> None:
    with pytest.raises(ParseError):
        parse_notion_datetime(text, "Asia/Kolkata")


# ---- amounts -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "paise"),
    [
        ("₹400.00", 40_000),
        ("₹1,515.00", 151_500),
        ("₹9,739.00", 973_900),
        ("₹1,00,000.00", 10_000_000),
        ("₹100,000.00", 10_000_000),
        ("1515", 151_500),
        ("₹0.50", 50),
        ("₹12.5", 1_250),
        ("Rs. 450", 45_000),
        ("INR 450.75", 45_075),
    ],
)
def test_parse_inr(text: str, paise: int) -> None:
    assert parse_inr(text) == paise


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("", "AMOUNT_INVALID"),
        ("abc", "AMOUNT_INVALID"),
        ("1e3", "AMOUNT_INVALID"),
        ("₹12.345", "AMOUNT_INVALID"),
        ("₹1,5", "AMOUNT_INVALID"),
        ("$400", "AMOUNT_INVALID"),
        ("-₹50.00", "AMOUNT_NOT_POSITIVE"),
        ("-50", "AMOUNT_NOT_POSITIVE"),
        ("₹-50", "AMOUNT_NOT_POSITIVE"),
        ("Rs. -50", "AMOUNT_NOT_POSITIVE"),
        ("(50.00)", "AMOUNT_NOT_POSITIVE"),
        ("₹0.00", "AMOUNT_NOT_POSITIVE"),
        ("₹1,00,00,00,001.00", "AMOUNT_TOO_LARGE"),
    ],
)
def test_bad_amounts(text: str, code: str) -> None:
    with pytest.raises(ParseError) as info:
        parse_inr(text)
    assert info.value.code == code


@given(st.integers(min_value=1, max_value=10**11))
def test_amount_round_trip_is_exact(paise: int) -> None:
    rupees, rest = divmod(paise, 100)
    assert parse_inr(f"₹{rupees:,}.{rest:02d}") == paise
    assert Decimal(parse_inr(f"{rupees}.{rest:02d}")) / 100 == Decimal(f"{rupees}.{rest:02d}")


# ---- relations and methods ---------------------------------------------------------------------


def test_relation_with_link() -> None:
    value = "Bills & Utilities (https://app.notion.com/p/Bills-Utilities-7b7679de869249bcb9a83086c23fe9ed?pvs=21)"
    assert parse_notion_relation(value) == Relation(
        "Bills & Utilities", "7b7679de869249bcb9a83086c23fe9ed"
    )


def test_relation_plain_text_and_blank() -> None:
    assert parse_notion_relation("Mysore") == Relation("Mysore", None)
    assert parse_notion_relation("   ") is None


def test_relation_name_may_contain_parentheses() -> None:
    value = "Dad (hospital) (https://www.notion.so/Dad-hospital-5357df3425a14749a0a2d0d4b1bf49c6)"
    assert parse_notion_relation(value) == Relation(
        "Dad (hospital)", "5357df3425a14749a0a2d0d4b1bf49c6"
    )


def test_multiple_relations_are_rejected() -> None:
    value = (
        "Food (https://app.notion.com/p/Food-075728dc13764f6081939f7fecb9b8b2), "
        "Travel (https://app.notion.com/p/Travel-b2ac000853bf49a8a12c33879e4d9b95)"
    )
    with pytest.raises(ParseError) as info:
        parse_notion_relation(value)
    assert info.value.code == "MULTIPLE_VALUES"


def test_link_without_name_is_rejected() -> None:
    with pytest.raises(ParseError):
        parse_notion_relation("(https://app.notion.com/p/075728dc13764f6081939f7fecb9b8b2)")


@pytest.mark.parametrize(
    ("text", "method"),
    [("UPI", "UPI"), ("upi", "UPI"), ("Card", "CARD"), (" Cash ", "CASH"), ("", None)],
)
def test_payment_method(text: str, method: str | None) -> None:
    assert parse_payment_method(text) == method


@pytest.mark.parametrize("text", ["NEFT", "Credit Card", "GPay", "cash/upi"])
def test_unknown_payment_methods_are_not_guessed(text: str) -> None:
    with pytest.raises(ParseError):
        parse_payment_method(text)


# ---- files -------------------------------------------------------------------------------------


def test_bom_and_blank_lines_are_handled() -> None:
    parsed = read_csv("\ufeffDate,Name\r\nAugust 1, 2025,tea\r\n,\r\n\r\n".encode())
    assert parsed.headers == ["Date", "Name"]
    assert parsed.had_bom is True
    assert parsed.blank_rows == 2
    assert parsed.rows == [["August 1", " 2025", "tea"]]  # unquoted comma splits, as in Excel


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"", "IMPORT_FILE_INVALID"),
        (b"Date,Name\n", "IMPORT_FILE_INVALID"),
        (b"Date,date\nx,y\n", "IMPORT_FILE_INVALID"),
        (b"\xff\xfeD\x00", "IMPORT_ENCODING"),
        (b"a" * (5 * 1024 * 1024 + 1), "IMPORT_TOO_LARGE"),
    ],
)
def test_bad_files(data: bytes, code: str) -> None:
    with pytest.raises(CsvFileError) as info:
        read_csv(data)
    assert info.value.code == code


def test_category_file_uses_only_names() -> None:
    data = b"Name,Total Expenses\nFood,\xe2\x82\xb912000\nFlat,0\nfood,1\n,\n"
    assert read_category_names(data) == ["Food", "Flat"]


@pytest.mark.parametrize(
    ("cell", "safe"),
    [
        ("=1+1", "'=1+1"),
        ("+91", "'+91"),
        ("-fee", "'-fee"),
        ("@x", "'@x"),
        ("tea", "tea"),
        ("", ""),
    ],
)
def test_csv_injection_is_escaped(cell: str, safe: str) -> None:
    assert escape_cell(cell) == safe
