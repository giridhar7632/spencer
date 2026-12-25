from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.core import clock
from tests.helpers import new_id
from tests.ledger_setup import API, Ledger

pytestmark = pytest.mark.integration


@pytest.fixture
def freeze(monkeypatch: pytest.MonkeyPatch) -> Any:
    def at(when: datetime) -> None:
        monkeypatch.setattr(clock, "utcnow", lambda: when)
        for module in ("app.modules.analytics.router", "app.modules.reports.service"):
            monkeypatch.setattr(f"{module}.utcnow", lambda: when)

    return at


async def get(ledger: Ledger, path: str, **params: Any) -> httpx.Response:
    return await ledger.api.get(f"{API}/analytics/{path}", headers=ledger.headers, params=params)


async def income(ledger: Ledger, amount: int, day: str) -> None:
    r = await ledger.api.put(
        f"{API}/income/{new_id()}",
        headers=ledger.headers,
        json={"to_account_id": ledger.bank, "amount_paise": amount, "occurred_on": day},
    )
    assert r.status_code == 201, r.text


async def test_month_defaults_to_the_users_local_month(ledger: Ledger, freeze: Any) -> None:
    await ledger.expense(10_000, occurred_on="2026-09-01")
    # 19:00 UTC on 31 Aug is already 1 Sep in India (the default timezone).
    freeze(datetime(2026, 8, 31, 19, 0, tzinfo=UTC))
    r = await get(ledger, "summary")
    assert (r.json()["month"], r.json()["expenses_paise"]) == ("2026-09", 10_000)
    await ledger.api.patch(f"{API}/me", headers=ledger.headers, json={"timezone": "UTC"})
    r = await get(ledger, "summary")
    assert (r.json()["month"], r.json()["expenses_paise"]) == ("2026-08", 0)


@pytest.mark.parametrize(
    "path", ["summary", "payment-methods", "accounts", "cash", "credit-cards", "compare"]
)
@pytest.mark.parametrize("bad", ["2026-13", "2026-8", "202608", "x"])
async def test_bad_month_is_422(ledger: Ledger, path: str, bad: str) -> None:
    r = await get(ledger, path, month=bad)
    assert r.status_code == 422


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"from": "2026-08-10", "to": "2026-08-01"}, "INVALID_DATE_RANGE"),
        ({"from": "2026-08-10"}, "INVALID_DATE_RANGE"),
        ({"from": "2010-01-01", "to": "2026-08-01"}, "INVALID_DATE_RANGE"),
        ({"from": "nope", "to": "2026-08-01"}, "VALIDATION_ERROR"),
    ],
)
async def test_bad_category_range(ledger: Ledger, params: dict[str, str], code: str) -> None:
    r = await get(ledger, "categories", **params)
    assert (r.status_code, r.json()["code"]) == (422, code)


async def test_categories_over_a_custom_range(ledger: Ledger) -> None:
    await ledger.expense(10_000, occurred_on="2026-07-31")
    await ledger.expense(20_000, occurred_on="2026-08-01", category_id=ledger.transport)
    await ledger.expense(30_000, occurred_on="2026-08-31")
    r = await get(ledger, "categories", **{"from": "2026-07-31", "to": "2026-08-01"})
    body = r.json()
    assert body["total_paise"] == 30_000  # both ends inclusive
    assert [(i["name"], i["amount_paise"]) for i in body["items"]] == [
        ("Transport", 20_000),
        ("Food", 10_000),
    ]


async def test_accounts_breakdown(ledger: Ledger) -> None:
    await ledger.expense(10_000, "UPI")
    await ledger.expense(30_000, "CARD")
    r = await get(ledger, "accounts", month="2026-08")
    assert [
        (i["name"], i["type"], i["amount_paise"], i["share_bps"]) for i in r.json()["items"]
    ] == [
        ("Axis Card", "CREDIT_CARD", 30_000, 7500),
        ("HDFC Savings", "BANK", 10_000, 2500),
    ]


async def test_trends_are_zero_filled_and_end_at_the_requested_month(ledger: Ledger) -> None:
    await income(ledger, 1_000_000, "2026-06-01")
    await ledger.expense(250_000, occurred_on="2026-08-15")
    r = await get(ledger, "trends", months=4, until="2026-08")
    points = r.json()["months"]
    assert [p["month"] for p in points] == ["2026-05", "2026-06", "2026-07", "2026-08"]
    assert [p["income_paise"] for p in points] == [0, 1_000_000, 0, 0]
    assert [p["expenses_paise"] for p in points] == [0, 0, 0, 250_000]
    assert points[1]["savings_rate_bps"] == 10_000
    assert points[0]["savings_rate_bps"] is None


async def test_trends_cross_year_boundaries(ledger: Ledger) -> None:
    await ledger.expense(100, occurred_on="2025-12-31")
    await ledger.expense(200, occurred_on="2026-01-01")
    points = (await get(ledger, "trends", months=2, until="2026-01")).json()["months"]
    assert [(p["month"], p["expenses_paise"]) for p in points] == [
        ("2025-12", 100),
        ("2026-01", 200),
    ]


@pytest.mark.parametrize("months", [0, 61, -1])
async def test_trends_window_is_bounded(ledger: Ledger, months: int) -> None:
    assert (await get(ledger, "trends", months=months)).status_code == 422


async def test_compare_with_previous_month(ledger: Ledger) -> None:
    await income(ledger, 1_000_000, "2026-07-01")
    await ledger.expense(200_000, occurred_on="2026-07-10")
    await income(ledger, 1_000_000, "2026-08-01")
    await ledger.expense(300_000, occurred_on="2026-08-10")
    await ledger.expense(50_000, occurred_on="2026-08-11", category_id=ledger.transport)
    body = (await get(ledger, "compare", month="2026-08")).json()
    assert body["previous_month"] == "2026-07"
    assert body["expenses"] == {
        "current_paise": 350_000,
        "previous_paise": 200_000,
        "delta_paise": 150_000,
        "pct_bps": 7500,
    }
    assert body["savings_rate"] == {"current_bps": 6500, "previous_bps": 8000, "delta_bps": -1500}
    by_name = {c["name"]: c for c in body["categories"]}
    assert (by_name["Food"]["delta_paise"], by_name["Food"]["pct_bps"]) == (100_000, 5000)
    assert (by_name["Transport"]["previous_paise"], by_name["Transport"]["pct_bps"]) == (0, None)


async def test_compare_handles_january(ledger: Ledger) -> None:
    body = (await get(ledger, "compare", month="2026-01")).json()
    assert body["previous_month"] == "2025-12"


async def test_cash_remaining_is_the_month_end_balance(ledger: Ledger) -> None:
    await ledger.transfer(ledger.bank, ledger.cash, 1_000_000, occurred_on="2026-07-30")
    await ledger.expense(50_000, "CASH", occurred_on="2026-08-03")
    await ledger.expense(70_000, "CASH", occurred_on="2026-09-03")  # after month end
    body = (await get(ledger, "cash", month="2026-08")).json()
    assert body["withdrawals_paise"] == 0  # the withdrawal was in July
    assert (body["spending_paise"], body["remaining_paise"]) == (50_000, 950_000)
    assert [a["balance_paise"] for a in body["accounts"]] == [950_000]


async def test_credit_card_outstanding_and_bill_payments(ledger: Ledger) -> None:
    await ledger.expense(107_400, "CARD", occurred_on="2026-08-04")
    await ledger.expense(20_000, "CARD", occurred_on="2026-08-25")
    await ledger.transfer(ledger.bank, ledger.card, 107_400, occurred_on="2026-08-20")
    body = (await get(ledger, "credit-cards", month="2026-08")).json()
    assert (body["spending_paise"], body["bill_payments_paise"], body["outstanding_paise"]) == (
        127_400,
        107_400,
        20_000,
    )
    assert body["cards"][0]["balance_paise"] == -20_000


async def test_figures_follow_edits_and_deletes(ledger: Ledger) -> None:
    tx = await ledger.expense(10_000, occurred_on="2026-08-05")
    assert (await get(ledger, "summary", month="2026-08")).json()["expenses_paise"] == 10_000
    await ledger.api.patch(
        f"{API}/transactions/{tx['id']}", headers=ledger.headers, json={"occurred_on": "2026-07-31"}
    )
    assert (await get(ledger, "summary", month="2026-08")).json()["expenses_paise"] == 0
    assert (await get(ledger, "summary", month="2026-07")).json()["expenses_paise"] == 10_000
    await ledger.api.delete(f"{API}/transactions/{tx['id']}", headers=ledger.headers)
    assert (await get(ledger, "summary", month="2026-07")).json()["expenses_paise"] == 0


async def test_analytics_require_auth(api: httpx.AsyncClient) -> None:
    for path in ("summary", "categories", "trends", "cash", "compare"):
        assert (await api.get(f"{API}/analytics/{path}")).status_code == 401
    assert (await api.get(f"{API}/reports/monthly/2026-08")).status_code == 401
