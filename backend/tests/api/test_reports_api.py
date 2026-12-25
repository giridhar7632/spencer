from datetime import UTC, datetime
from typing import Any

import pytest

from tests.helpers import new_id
from tests.ledger_setup import API, Ledger

pytestmark = pytest.mark.integration


@pytest.fixture
def freeze(monkeypatch: pytest.MonkeyPatch) -> Any:
    def at(when: datetime) -> None:
        for module in ("app.modules.analytics.router", "app.modules.reports.service"):
            monkeypatch.setattr(f"{module}.utcnow", lambda: when)

    return at


async def august_ledger(ledger: Ledger) -> None:
    """The plan's month: salary, ATM, cash and card spending, card bill, SIP."""
    for month, food in (("07", 300_000), ("08", 450_000)):
        r = await ledger.api.put(
            f"{API}/income/{new_id()}",
            headers=ledger.headers,
            json={
                "to_account_id": ledger.bank,
                "amount_paise": 9_000_000,
                "occurred_on": f"2026-{month}-01",
            },
        )
        assert r.status_code == 201
        await ledger.expense(food, occurred_on=f"2026-{month}-10")
    await ledger.transfer(ledger.bank, ledger.cash, 1_000_000, occurred_on="2026-08-02")
    await ledger.expense(50_000, "CASH", occurred_on="2026-08-03", category_id=ledger.transport)
    await ledger.expense(107_400, "CARD", occurred_on="2026-08-04", category_id=ledger.shopping)
    await ledger.transfer(ledger.bank, ledger.card, 107_400, occurred_on="2026-08-20")
    r = await ledger.api.put(
        f"{API}/investments/{new_id()}",
        headers=ledger.headers,
        json={
            "to_account_id": ledger.investments,
            "payment_method": "UPI",
            "category_id": ledger.sip,
            "amount_paise": 500_000,
            "occurred_on": "2026-08-05",
        },
    )
    assert r.status_code == 201


async def test_full_monthly_report(ledger: Ledger, freeze: Any) -> None:
    freeze(datetime(2026, 9, 2, 6, 0, tzinfo=UTC))
    await august_ledger(ledger)
    r = await ledger.api.get(f"{API}/reports/monthly/2026-08", headers=ledger.headers)
    assert r.status_code == 200, r.text
    report = r.json()
    assert (report["title"], report["is_partial"], report["days_counted"]) == (
        "August 2026",
        False,
        31,
    )
    s = report["summary"]
    assert (s["income_paise"], s["expenses_paise"], s["investments_paise"]) == (
        9_000_000,
        607_400,
        500_000,
    )
    assert (s["savings_paise"], s["savings_rate_bps"]) == (8_392_600, 9325)
    assert [c["name"] for c in report["top_categories"]] == ["Food", "Shopping", "Transport"]
    assert [m["payment_method"] for m in report["payment_methods"]] == ["UPI", "CARD", "CASH"]
    assert report["cash"] == {
        "withdrawals_paise": 1_000_000,
        "spending_paise": 50_000,
        "remaining_paise": 950_000,
    }
    assert report["credit_cards"] == {
        "spending_paise": 107_400,
        "bill_payments_paise": 107_400,
        "outstanding_paise": 0,
    }
    assert report["changes"]["expenses"]["previous_paise"] == 300_000
    assert report["changes"]["savings_rate"]["previous_bps"] == 9667

    insights = {i["code"]: i["text"] for i in report["insights"]}
    assert insights["TOP_CATEGORIES"] == (
        "Most of your spending went to Food ₹4,500, Shopping ₹1,074, Transport ₹500."
    )
    assert insights["CATEGORY_UP"] == "Food rose 50% to ₹4,500 (from ₹3,000)."
    # 96.7% -> 93.3% is under the 5-point threshold, so the rate is stated without a comparison.
    assert insights["SAVINGS_RATE"] == "You saved 93.3% of your income."
    assert (
        insights["CASH_FLOW"] == "You withdrew ₹10,000 in cash and recorded ₹500 of cash spending."
    )
    assert insights["CARD_SPENDING"] == "Card spending was ₹1,074."
    assert insights["NO_SPEND_DAYS"] == "28 days in August without any spending."
    assert [i["code"] for i in report["insights"]] == [
        "TOP_CATEGORIES",
        "CATEGORY_UP",
        "SAVINGS_RATE",
        "CASH_FLOW",
        "CARD_SPENDING",
        "NO_SPEND_DAYS",
    ]


async def test_a_large_savings_rate_drop_is_flagged(ledger: Ledger, freeze: Any) -> None:
    freeze(datetime(2026, 9, 2, 6, 0, tzinfo=UTC))
    for month, spent in (("07", 100_000), ("08", 600_000)):
        await ledger.api.put(
            f"{API}/income/{new_id()}",
            headers=ledger.headers,
            json={
                "to_account_id": ledger.bank,
                "amount_paise": 1_000_000,
                "occurred_on": f"2026-{month}-01",
            },
        )
        await ledger.expense(spent, occurred_on=f"2026-{month}-10")
    report = (await ledger.api.get(f"{API}/reports/monthly/2026-08", headers=ledger.headers)).json()
    flagged = next(i for i in report["insights"] if i["code"] == "SAVINGS_RATE_CHANGE")
    assert (flagged["tone"], flagged["text"]) == (
        "attention",
        "You saved 40% of your income, down from 90% last month.",
    )


async def test_a_running_month_counts_only_days_so_far(ledger: Ledger, freeze: Any) -> None:
    freeze(datetime(2026, 8, 10, 6, 0, tzinfo=UTC))
    await ledger.expense(1_000, occurred_on="2026-08-03")
    report = (await ledger.api.get(f"{API}/reports/monthly/2026-08", headers=ledger.headers)).json()
    assert (report["is_partial"], report["days_counted"]) == (True, 10)
    no_spend = next(i for i in report["insights"] if i["code"] == "NO_SPEND_DAYS")
    assert no_spend["text"] == "9 days in August without any spending."


async def test_future_and_empty_months(ledger: Ledger, freeze: Any) -> None:
    freeze(datetime(2026, 8, 10, 6, 0, tzinfo=UTC))
    future = (await ledger.api.get(f"{API}/reports/monthly/2027-03", headers=ledger.headers)).json()
    assert (future["days_counted"], future["insights"], future["top_categories"]) == (0, [], [])
    assert future["summary"]["savings_rate_bps"] is None


async def test_report_reflects_edits_immediately(ledger: Ledger, freeze: Any) -> None:
    freeze(datetime(2026, 9, 2, 6, 0, tzinfo=UTC))
    tx = await ledger.expense(10_000, occurred_on="2026-08-05")
    url = f"{API}/reports/monthly/2026-08"
    assert (await ledger.api.get(url, headers=ledger.headers)).json()["summary"][
        "expenses_paise"
    ] == 10_000
    await ledger.api.patch(
        f"{API}/transactions/{tx['id']}", headers=ledger.headers, json={"amount_paise": 25_000}
    )
    assert (await ledger.api.get(url, headers=ledger.headers)).json()["summary"][
        "expenses_paise"
    ] == 25_000


async def test_report_list_is_newest_first(ledger: Ledger, freeze: Any) -> None:
    freeze(datetime(2026, 8, 10, 6, 0, tzinfo=UTC))
    await ledger.expense(10_000, occurred_on="2026-07-05")
    r = await ledger.api.get(f"{API}/reports/monthly", headers=ledger.headers, params={"limit": 3})
    items = r.json()["items"]
    assert [(i["month"], i["is_partial"]) for i in items] == [
        ("2026-08", True),
        ("2026-07", False),
        ("2026-06", False),
    ]
    assert items[1]["expenses_paise"] == 10_000
    assert items[1]["title"] == "July 2026"


@pytest.mark.parametrize("bad", ["2026-13", "aug", "2026-8"])
async def test_report_month_is_validated(ledger: Ledger, bad: str) -> None:
    r = await ledger.api.get(f"{API}/reports/monthly/{bad}", headers=ledger.headers)
    assert r.status_code == 422


@pytest.mark.parametrize("limit", [0, 37])
async def test_report_list_limit_is_bounded(ledger: Ledger, limit: int) -> None:
    r = await ledger.api.get(
        f"{API}/reports/monthly", headers=ledger.headers, params={"limit": limit}
    )
    assert r.status_code == 422
