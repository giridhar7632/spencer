"""Parsers for Notion's CSV export. Pure and strict: a value is either understood or reported.

Nothing is guessed. A blank payment method stays blank, notes are copied verbatim, and a value
that does not match a known Notion format becomes a row error the user can see.
"""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from app.modules.transactions.domain import MAX_AMOUNT_PAISE

_MONTHS = {
    name: number
    for number, full in enumerate(
        (
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ),
        start=1,
    )
    for name in (full, full[:3])
}
_LONG_DATE = re.compile(r"^([A-Za-z]{3,9})\.? (\d{1,2}), (\d{4})$")
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_TIME = re.compile(r"^(\d{1,2}):(\d{2})(?: ?([AaPp][Mm]))?$")
_AMOUNT = re.compile(r"^(?:₹|Rs\.?|INR)?\s*(\d{1,3}(?:,\d{2,3})+|\d+)(?:\.(\d{1,2}))?$")
_NEGATIVE = re.compile(r"^(?:\(|-|(?:₹|Rs\.?|INR)\s*-)")  # -50, -₹50, ₹-50, (50)
_LINK = re.compile(r"\s*\((https?://[^\s)]+)\)$")
_PAGE_ID = re.compile(r"[0-9a-f]{32}")
PAYMENT_METHODS = {"upi": "UPI", "card": "CARD", "cash": "CASH"}


class ParseError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class Relation:
    name: str
    page_id: str | None  # Notion's 32-hex page id, when the export included the link


def normalize_text(value: str) -> str:
    """Lower-case, single-spaced. Used only for matching, never for storage."""
    return " ".join(value.lower().split())


def parse_notion_date(value: str) -> date:
    text = value.strip()
    if "→" in text:
        raise ParseError("DATE_RANGE", "date ranges are not supported; use a single date")
    if m := _LONG_DATE.match(text):
        month = _MONTHS.get(m.group(1).lower())
        if month is None:
            raise ParseError("DATE_INVALID", f"unknown month {m.group(1)!r}")
        return _date(int(m.group(3)), month, int(m.group(2)))
    if m := _ISO_DATE.match(text):
        return _date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    raise ParseError("DATE_INVALID", "expected a date like 'August 17, 2025'")


def _date(year: int, month: int, day: int) -> date:
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise ParseError("DATE_INVALID", "that date does not exist") from exc


def parse_notion_datetime(value: str, timezone: str) -> datetime:
    """'August 17, 2025 11:33 AM' in `timezone` -> an aware UTC datetime."""
    text = value.strip()
    head, sep, clock = text.rpartition(" ")
    if not sep:
        raise ParseError("DATETIME_INVALID", "expected a date and time")
    meridiem = None
    if clock.upper() in ("AM", "PM"):
        meridiem = clock
        head, sep, clock = head.rpartition(" ")
    day = parse_notion_date(head)
    m = _TIME.match(clock if meridiem is None else f"{clock} {meridiem}")
    if not m:
        raise ParseError("DATETIME_INVALID", "expected a time like '11:33 AM'")
    hour, minute = int(m.group(1)), int(m.group(2))
    if m.group(3):
        if not 1 <= hour <= 12:
            raise ParseError("DATETIME_INVALID", "hour must be 1-12 with AM/PM")
        hour = hour % 12 + (12 if m.group(3).lower() == "pm" else 0)
    if hour > 23 or minute > 59:
        raise ParseError("DATETIME_INVALID", "that time does not exist")
    local = datetime(day.year, day.month, day.day, hour, minute, tzinfo=ZoneInfo(timezone))
    return local.astimezone(UTC)


def parse_inr(value: str) -> int:
    """'₹1,00,000.00' -> 10_000_000 paise. Exact: no floats are involved."""
    text = value.strip()
    if _NEGATIVE.match(text):
        raise ParseError("AMOUNT_NOT_POSITIVE", "amount must be positive")
    m = _AMOUNT.match(text)
    if not m:
        raise ParseError("AMOUNT_INVALID", "expected an amount like '₹1,515.00'")
    rupees = int(m.group(1).replace(",", ""))
    fraction = (m.group(2) or "").ljust(2, "0")
    paise = rupees * 100 + int(fraction or "0")
    if paise <= 0:
        raise ParseError("AMOUNT_NOT_POSITIVE", "amount must be positive")
    if paise > MAX_AMOUNT_PAISE:
        raise ParseError("AMOUNT_TOO_LARGE", "amount is larger than any single transaction allowed")
    return paise


def parse_notion_relation(value: str) -> Relation | None:
    """'Food (https://app.notion.com/p/Food-0757…b2?pvs=21)' -> Relation('Food', '0757…b2')."""
    text = value.strip()
    if not text:
        return None
    if text.count("(http") > 1:
        raise ParseError("MULTIPLE_VALUES", "more than one value; pick a single category or trip")
    page_id = None
    if m := _LINK.search(text):
        ids = _PAGE_ID.findall(m.group(1).split("?")[0])
        page_id = ids[-1] if ids else None
        text = text[: m.start()].strip()
    if not text:
        raise ParseError("RELATION_WITHOUT_NAME", "the linked page has no name in the export")
    return Relation(text, page_id)


def parse_payment_method(value: str) -> str | None:
    text = value.strip()
    if not text:
        return None  # very old rows have no method; it stays unknown
    method = PAYMENT_METHODS.get(text.lower())
    if method is None:
        raise ParseError("PAYMENT_METHOD_INVALID", "payment method must be UPI, Card or Cash")
    return method
