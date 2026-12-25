from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.money import format_bps, format_inr
from app.modules.analytics.definitions import MonthFigures, change, ratio_bps, share_bps
from app.modules.analytics.periods import Month, elapsed_days, local_today

# ---- money formatting --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("paise", "text"),
    [
        (0, "₹0"),
        (50, "₹0.50"),
        (45000, "₹450"),
        (107450, "₹1,074.50"),
        (151500, "₹1,515"),
        (10_000_000, "₹1,00,000"),
        (1_234_567_890, "₹1,23,45,678.90"),
        (-50_000, "-₹500"),
    ],
)
def test_format_inr_uses_indian_grouping(paise: int, text: str) -> None:
    assert format_inr(paise) == text


@pytest.mark.parametrize(
    ("bps", "text"),
    [(0, "0%"), (8703, "87%"), (9375, "93.8%"), (3333, "33.3%"), (10000, "100%"), (-450, "-4.5%")],
)
def test_format_bps(bps: int, text: str) -> None:
    assert format_bps(bps) == text


# ---- ratios ------------------------------------------------------------------------------------


def reference_bps(n: int, d: int) -> int:
    """Independent implementation with Decimal, rounding half away from zero."""
    value = Decimal(abs(n)) * 10000 / Decimal(abs(d))
    rounded = int(value.quantize(Decimal(1), ROUND_HALF_UP))
    return -rounded if (n < 0) != (d < 0) else rounded


@given(st.integers(-(10**14), 10**14), st.integers(-(10**14), 10**14).filter(lambda d: d != 0))
def test_ratio_matches_a_decimal_reference(n: int, d: int) -> None:
    assert ratio_bps(n, d) == reference_bps(n, d)


@pytest.mark.parametrize(
    ("n", "d", "bps"),
    [(1, 3, 3333), (2, 3, 6667), (1, 8, 1250), (1, 20000, 1), (1, 20001, 0), (-1, 3, -3333)],
)
def test_ratio_examples(n: int, d: int, bps: int) -> None:
    assert ratio_bps(n, d) == bps


def test_ratio_of_zero_denominator_is_undefined() -> None:
    assert ratio_bps(5, 0) is None


def test_share_is_undefined_without_positive_spending() -> None:
    assert share_bps(10, 0) is None
    assert share_bps(-9000, -9000) is None  # refund-only month
    assert share_bps(5, 10) == 5000


def test_month_figures() -> None:
    f = MonthFigures(income=9_000_000, expense_gross=200_000, refunds=42_600, investments=500_000)
    assert f.expenses == 157_400
    assert f.savings == 8_842_600
    assert f.net_cash_flow == 8_342_600
    assert f.savings_rate_bps == 9825
    assert MonthFigures().savings_rate_bps is None


@pytest.mark.parametrize(
    ("current", "previous", "delta", "pct"),
    [
        (150, 100, 50, 5000),
        (50, 100, -50, -5000),
        (100, 0, 100, None),  # previous is zero: no percentage
        (0, 0, 0, None),
        (-50, -100, 50, 5000),  # less negative is an improvement: positive change
        (-150, -100, -50, -5000),
    ],
)
def test_change(current: int, previous: int, delta: int, pct: int | None) -> None:
    c = change(current, previous)
    assert (c.delta, c.pct_bps) == (delta, pct)


# ---- months ------------------------------------------------------------------------------------


def test_month_navigation_and_bounds() -> None:
    m = Month.parse("2026-12")
    assert (str(m.next()), str(m.previous()), str(m.minus(12))) == ("2027-01", "2026-11", "2025-12")
    assert (m.start, m.end, m.last_day) == (date(2026, 12, 1), date(2027, 1, 1), date(2026, 12, 31))
    assert Month.parse("2028-02").days == 29
    assert Month.parse("2026-02").days == 28
    assert Month.parse("2026-01").minus(1) == Month(2025, 12)
    assert Month.parse("2026-03").minus(14) == Month(2025, 1)


@pytest.mark.parametrize("bad", ["2026-13", "2026-00", "26-08", "2026-8", "2026/08", "", "x"])
def test_month_parse_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        Month.parse(bad)


def test_local_today_follows_the_users_timezone() -> None:
    # 23:59 IST on 31 Aug is 18:29 UTC; 00:01 IST on 1 Sep is still 31 Aug in UTC.
    assert local_today(datetime(2026, 8, 31, 18, 29, tzinfo=UTC), "Asia/Kolkata") == date(
        2026, 8, 31
    )
    assert local_today(datetime(2026, 8, 31, 18, 31, tzinfo=UTC), "Asia/Kolkata") == date(
        2026, 9, 1
    )
    assert local_today(datetime(2026, 8, 31, 18, 31, tzinfo=UTC), "UTC") == date(2026, 8, 31)


def test_elapsed_days() -> None:
    aug = Month.parse("2026-08")
    assert elapsed_days(aug, date(2026, 7, 31)) == 0
    assert elapsed_days(aug, date(2026, 8, 17)) == 17
    assert elapsed_days(aug, date(2026, 9, 1)) == 31
