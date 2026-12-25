"""Monthly report insights. Deterministic rules with templated wording (plan section 16).

No LLM is involved: every figure comes from the ledger, and the same inputs always produce the
same insights in the same order.
"""

from dataclasses import dataclass
from typing import Literal

from app.core.money import format_bps, format_inr
from app.modules.analytics.definitions import MonthFigures, change

# A category change is worth mentioning only when it is both relatively and absolutely large.
CATEGORY_CHANGE_MIN_BPS = 3_000  # 30%
CATEGORY_CHANGE_MIN_PAISE = 100_000  # ₹1,000
MAX_CATEGORY_INSIGHTS = 3
SAVINGS_RATE_MIN_CHANGE_BPS = 500  # 5 percentage points
CARD_CHANGE_MIN_BPS = 2_000  # 20%
CARD_CHANGE_MIN_PAISE = 100_000

Tone = Literal["positive", "neutral", "attention"]


@dataclass(frozen=True, slots=True)
class Insight:
    code: str
    tone: Tone
    text: str


@dataclass(frozen=True, slots=True)
class CategoryAmount:
    key: str  # category id, or "" for uncategorised
    name: str
    amount_paise: int


@dataclass(frozen=True, slots=True)
class InsightInputs:
    month_name: str
    figures: MonthFigures
    previous: MonthFigures
    has_previous: bool
    categories: list[CategoryAmount]
    previous_categories: list[CategoryAmount]
    cash_withdrawn_paise: int
    cash_spent_paise: int
    card_spending_paise: int
    previous_card_spending_paise: int
    days_counted: int
    days_without_spending: int


def build_insights(i: InsightInputs) -> list[Insight]:
    out: list[Insight] = []
    out += _top_categories(i)
    out += _category_changes(i)
    out += _savings_rate(i)
    out += _cash(i)
    out += _cards(i)
    out += _no_spend_days(i)
    return out


def _top_categories(i: InsightInputs) -> list[Insight]:
    top = [c for c in i.categories if c.amount_paise > 0][:3]
    if not top:
        return []
    parts = ", ".join(f"{c.name} {format_inr(c.amount_paise)}" for c in top)
    return [Insight("TOP_CATEGORIES", "neutral", f"Most of your spending went to {parts}.")]


def _category_changes(i: InsightInputs) -> list[Insight]:
    if not i.has_previous:
        return []
    now = {c.key: c for c in i.categories}
    before = {c.key: c for c in i.previous_categories}
    candidates = []
    for key in now.keys() | before.keys():
        cur, prev = now.get(key), before.get(key)
        current, previous = (cur.amount_paise if cur else 0), (prev.amount_paise if prev else 0)
        c = change(current, previous)
        if previous <= 0 or c.pct_bps is None:
            continue  # new categories are covered by "top categories"; avoid "infinite %"
        if abs(c.delta) >= CATEGORY_CHANGE_MIN_PAISE and abs(c.pct_bps) >= CATEGORY_CHANGE_MIN_BPS:
            name = (cur or prev).name  # type: ignore[union-attr]
            candidates.append((abs(c.delta), name, c.delta, c.pct_bps, previous, current))
    candidates.sort(key=lambda x: (-x[0], x[1].lower()))
    insights = []
    for _, name, delta, pct, previous, current in candidates[:MAX_CATEGORY_INSIGHTS]:
        if delta > 0:
            text = (
                f"{name} rose {format_bps(pct)} to {format_inr(current)} "
                f"(from {format_inr(previous)})."
            )
            insights.append(Insight("CATEGORY_UP", "attention", text))
        else:
            text = (
                f"{name} fell {format_bps(-pct)} to {format_inr(current)} "
                f"(from {format_inr(previous)})."
            )
            insights.append(Insight("CATEGORY_DOWN", "positive", text))
    return insights


def _savings_rate(i: InsightInputs) -> list[Insight]:
    rate = i.figures.savings_rate_bps
    if rate is None:
        return []
    previous = i.previous.savings_rate_bps if i.has_previous else None
    if previous is not None and abs(rate - previous) >= SAVINGS_RATE_MIN_CHANGE_BPS:
        up = rate > previous
        direction = "up" if up else "down"
        tone: Tone = "positive" if up else "attention"
        text = (
            f"You saved {format_bps(rate)} of your income, {direction} from "
            f"{format_bps(previous)} last month."
        )
        return [Insight("SAVINGS_RATE_CHANGE", tone, text)]
    tone_now: Tone = "positive" if rate > 0 else "attention"
    return [Insight("SAVINGS_RATE", tone_now, f"You saved {format_bps(rate)} of your income.")]


def _cash(i: InsightInputs) -> list[Insight]:
    if i.cash_withdrawn_paise == 0 and i.cash_spent_paise == 0:
        return []
    text = (
        f"You withdrew {format_inr(i.cash_withdrawn_paise)} in cash and recorded "
        f"{format_inr(i.cash_spent_paise)} of cash spending."
    )
    return [Insight("CASH_FLOW", "neutral", text)]


def _cards(i: InsightInputs) -> list[Insight]:
    if i.card_spending_paise == 0:
        return []
    c = change(i.card_spending_paise, i.previous_card_spending_paise)
    large = (
        i.has_previous
        and i.previous_card_spending_paise > 0
        and c.pct_bps is not None
        and abs(c.delta) >= CARD_CHANGE_MIN_PAISE
        and abs(c.pct_bps) >= CARD_CHANGE_MIN_BPS
    )
    if large and c.pct_bps is not None:
        word = "more" if c.delta > 0 else "less"
        tone: Tone = "attention" if c.delta > 0 else "positive"
        text = (
            f"Card spending was {format_inr(i.card_spending_paise)}, "
            f"{format_bps(abs(c.pct_bps))} {word} than last month."
        )
        return [Insight("CARD_SPENDING_CHANGE", tone, text)]
    return [
        Insight(
            "CARD_SPENDING",
            "neutral",
            f"Card spending was {format_inr(i.card_spending_paise)}.",
        )
    ]


def _no_spend_days(i: InsightInputs) -> list[Insight]:
    if i.days_counted == 0 or i.days_without_spending == 0:
        return []
    days = i.days_without_spending
    noun = "day" if days == 1 else "days"
    return [
        Insight(
            "NO_SPEND_DAYS",
            "positive",
            f"{days} {noun} in {i.month_name} without any spending.",
        )
    ]
