"""What every number in the app means. The single source of the metric definitions.

Counted: POSTED, not deleted, grouped by the local calendar date `occurred_on`.

    income          sum of INCOME
    expenses        sum of EXPENSE - sum of REFUND   (a refund counts in the month it happens)
    investments     sum of INVESTMENT                (not spending; counted as saved)
    savings         income - expenses
    savings rate    savings / income                 (null when income is 0)
    net cash flow   income - expenses - investments

TRANSFERs (ATM withdrawals, card bill payments) are never income or spending.

Ratios are integer basis points (1 bps = 0.01%) rounded half away from zero, so the server and
the mobile app compute identical values. The mobile app mirrors this file and both run the golden
fixtures in shared/fixtures/analytics.
"""

from dataclasses import dataclass

COUNTED_STATUS = "POSTED"
SPENDING_TYPES = ("EXPENSE", "REFUND")
UNKNOWN_PAYMENT_METHOD = "UNKNOWN"


def ratio_bps(numerator: int, denominator: int) -> int | None:
    """numerator / denominator in basis points, rounded half away from zero."""
    if denominator == 0:
        return None
    quotient, remainder = divmod(abs(numerator) * 10_000, abs(denominator))
    if remainder * 2 >= abs(denominator):
        quotient += 1
    negative = (numerator < 0) != (denominator < 0)
    return -quotient if negative and quotient else quotient


@dataclass(frozen=True, slots=True)
class MonthFigures:
    income: int = 0
    expense_gross: int = 0
    refunds: int = 0
    investments: int = 0

    @property
    def expenses(self) -> int:
        return self.expense_gross - self.refunds

    @property
    def savings(self) -> int:
        return self.income - self.expenses

    @property
    def net_cash_flow(self) -> int:
        return self.income - self.expenses - self.investments

    @property
    def savings_rate_bps(self) -> int | None:
        return ratio_bps(self.savings, self.income)


@dataclass(frozen=True, slots=True)
class Change:
    current: int
    previous: int
    delta: int
    pct_bps: int | None  # null when the previous value is 0


def change(current: int, previous: int) -> Change:
    """Relative to the size of the previous value, so the sign always follows `delta`."""
    delta = current - previous
    return Change(current, previous, delta, ratio_bps(delta, abs(previous)))


def share_bps(part: int, total: int) -> int | None:
    """Share of spending. Undefined when there is no positive spending to share."""
    return ratio_bps(part, total) if total > 0 else None
