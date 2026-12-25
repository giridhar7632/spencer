from dataclasses import replace

from app.modules.analytics.definitions import MonthFigures
from app.modules.reports.insights import CategoryAmount, InsightInputs, build_insights


def inputs(**overrides: object) -> InsightInputs:
    base = InsightInputs(
        month_name="August",
        figures=MonthFigures(income=9_000_000, expense_gross=1_000_000),
        previous=MonthFigures(income=9_000_000, expense_gross=1_000_000),
        has_previous=True,
        categories=[],
        previous_categories=[],
        cash_withdrawn_paise=0,
        cash_spent_paise=0,
        card_spending_paise=0,
        previous_card_spending_paise=0,
        days_counted=31,
        days_without_spending=0,
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


def codes(i: InsightInputs) -> list[str]:
    return [x.code for x in build_insights(i)]


def test_top_categories_lists_at_most_three_with_amounts() -> None:
    cats = [
        CategoryAmount("1", "Food", 600_000),
        CategoryAmount("2", "Travel", 300_000),
        CategoryAmount("3", "Shopping", 100_000),
        CategoryAmount("4", "Transport", 50_000),
    ]
    insight = build_insights(inputs(categories=cats))[0]
    assert insight.code == "TOP_CATEGORIES"
    assert (
        insight.text == "Most of your spending went to Food ₹6,000, Travel ₹3,000, Shopping ₹1,000."
    )


def test_category_change_needs_both_30_percent_and_1000_rupees() -> None:
    before = [CategoryAmount("1", "Food", 300_000), CategoryAmount("2", "Fees", 1_000)]
    small_abs = [
        CategoryAmount("1", "Food", 300_000),
        CategoryAmount("2", "Fees", 2_000),
    ]  # +100%, ₹10
    small_pct = [CategoryAmount("1", "Food", 360_000)]  # +20%, ₹600
    big = [CategoryAmount("1", "Food", 450_000)]  # +50%, ₹1,500
    assert "CATEGORY_UP" not in codes(inputs(categories=small_abs, previous_categories=before))
    assert "CATEGORY_UP" not in codes(inputs(categories=small_pct, previous_categories=before))
    texts = [x.text for x in build_insights(inputs(categories=big, previous_categories=before))]
    assert "Food rose 50% to ₹4,500 (from ₹3,000)." in texts


def test_category_drop_is_positive() -> None:
    before = [CategoryAmount("1", "Travel", 1_000_000)]
    now = [CategoryAmount("1", "Travel", 200_000)]
    insight = next(
        x
        for x in build_insights(inputs(categories=now, previous_categories=before))
        if x.code == "CATEGORY_DOWN"
    )
    assert (insight.tone, insight.text) == ("positive", "Travel fell 80% to ₹2,000 (from ₹10,000).")


def test_category_that_disappears_counts_as_a_drop() -> None:
    before = [CategoryAmount("1", "Flat", 2_000_000)]
    assert "CATEGORY_DOWN" in codes(inputs(categories=[], previous_categories=before))


def test_no_month_over_month_insights_without_a_previous_month() -> None:
    before = [CategoryAmount("1", "Food", 100_000)]
    now = [CategoryAmount("1", "Food", 900_000)]
    result = codes(inputs(categories=now, previous_categories=before, has_previous=False))
    assert "CATEGORY_UP" not in result
    assert "SAVINGS_RATE_CHANGE" not in result


def test_savings_rate_change_and_plain_rate() -> None:
    better = inputs(previous=MonthFigures(income=9_000_000, expense_gross=4_500_000))
    insight = next(x for x in build_insights(better) if x.code == "SAVINGS_RATE_CHANGE")
    assert insight.text == "You saved 88.9% of your income, up from 50% last month."
    steady = next(x for x in build_insights(inputs()) if x.code == "SAVINGS_RATE")
    assert steady.text == "You saved 88.9% of your income."


def test_no_savings_rate_without_income() -> None:
    result = codes(inputs(figures=MonthFigures(expense_gross=100)))
    assert not {"SAVINGS_RATE", "SAVINGS_RATE_CHANGE"} & set(result)


def test_cash_and_card_insights() -> None:
    i = inputs(
        cash_withdrawn_paise=1_000_000,
        cash_spent_paise=50_000,
        card_spending_paise=600_000,
        previous_card_spending_paise=300_000,
    )
    texts = {x.code: x.text for x in build_insights(i)}
    assert texts["CASH_FLOW"] == "You withdrew ₹10,000 in cash and recorded ₹500 of cash spending."
    assert texts["CARD_SPENDING_CHANGE"] == "Card spending was ₹6,000, 100% more than last month."


def test_no_spend_days_wording() -> None:
    one = next(
        x for x in build_insights(inputs(days_without_spending=1)) if x.code == "NO_SPEND_DAYS"
    )
    many = next(
        x for x in build_insights(inputs(days_without_spending=9)) if x.code == "NO_SPEND_DAYS"
    )
    assert one.text == "1 day in August without any spending."
    assert many.text == "9 days in August without any spending."


def test_insights_are_deterministic() -> None:
    i = inputs(
        categories=[CategoryAmount("1", "Food", 900_000), CategoryAmount("2", "Bills", 900_000)],
        previous_categories=[
            CategoryAmount("1", "Food", 300_000),
            CategoryAmount("2", "Bills", 300_000),
        ],
    )
    first = build_insights(i)
    assert all(build_insights(i) == first for _ in range(5))
    ups = [x.text for x in first if x.code == "CATEGORY_UP"]
    assert ups == sorted(ups)  # ties broken by name


def test_empty_month_has_no_insights() -> None:
    empty = inputs(figures=MonthFigures(), previous=MonthFigures(), has_previous=False)
    assert build_insights(empty) == []
