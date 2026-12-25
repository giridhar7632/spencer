import time
import uuid
from datetime import date

import pytest

from app.core.ids import uuid7
from app.modules.accounts.domain import (
    ACCOUNT_TYPES,
    methods_broken_by_type,
    type_allowed_for_method,
)
from app.modules.trips.domain import dates_are_ordered


def test_uuid7_has_version_and_variant_bits() -> None:
    value = uuid7()
    assert value.version == 7
    assert value.variant == uuid.RFC_4122


def test_uuid7_embeds_the_current_millisecond_timestamp() -> None:
    before = int(time.time() * 1000)
    value = uuid7()
    after = int(time.time() * 1000)
    assert before <= value.int >> 80 <= after


def test_uuid7_values_are_unique_and_roughly_time_ordered() -> None:
    first = uuid7()
    time.sleep(0.003)
    second = uuid7()
    assert first != second
    assert first.int < second.int
    assert len({uuid7() for _ in range(2000)}) == 2000


@pytest.mark.parametrize(
    ("method", "account_type", "allowed"),
    [
        ("UPI", "BANK", True),
        ("CARD", "CREDIT_CARD", True),
        ("CASH", "CASH", True),
        ("UPI", "CASH", False),
        ("UPI", "CREDIT_CARD", False),
        ("UPI", "INVESTMENT", False),
        ("CARD", "BANK", False),
        ("CASH", "BANK", False),
        ("CASH", "OTHER", False),
        ("NEFT", "BANK", False),
    ],
)
def test_payment_method_account_type_rules(method: str, account_type: str, allowed: bool) -> None:
    assert type_allowed_for_method(method, account_type) is allowed


def test_every_account_type_is_known() -> None:
    assert set(ACCOUNT_TYPES) == {"BANK", "CREDIT_CARD", "CASH", "INVESTMENT", "OTHER"}


def test_methods_broken_by_type_change() -> None:
    assert methods_broken_by_type(["UPI"], "BANK") == []
    assert methods_broken_by_type(["UPI"], "OTHER") == ["UPI"]
    assert methods_broken_by_type(["UPI", "CARD"], "CREDIT_CARD") == ["UPI"]
    assert methods_broken_by_type([], "OTHER") == []


@pytest.mark.parametrize(
    ("start", "end", "ok"),
    [
        (date(2025, 8, 1), date(2025, 8, 5), True),
        (date(2025, 8, 5), date(2025, 8, 5), True),
        (date(2025, 8, 6), date(2025, 8, 5), False),
        (None, date(2025, 8, 5), True),
        (date(2025, 8, 5), None, True),
        (None, None, True),
    ],
)
def test_trip_dates(start: date | None, end: date | None, ok: bool) -> None:
    assert dates_are_ordered(start, end) is ok
