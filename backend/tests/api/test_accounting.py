"""The money rules from the plan, end to end through the API and the ledger view."""

import asyncpg
import httpx
import pytest

from tests.helpers import new_id
from tests.ledger_setup import API, Ledger, spending

pytestmark = pytest.mark.integration


async def test_atm_withdrawal_is_a_transfer_not_spending(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    await ledger.transfer(ledger.bank, ledger.cash, 1_000_000)
    b = await ledger.balances()
    assert (b["bank"], b["cash"]) == (-1_000_000, 1_000_000)
    assert await spending(admin_conn) == 0


async def test_cash_purchase_after_withdrawal_is_spending(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    await ledger.transfer(ledger.bank, ledger.cash, 1_000_000)
    tx = await ledger.expense(50_000, "CASH")
    assert tx["from_account_id"] == ledger.cash  # inferred from the payment method
    assert (await ledger.balances())["cash"] == 950_000
    assert await spending(admin_conn) == 50_000


async def test_card_purchase_is_counted_once_even_after_the_bill_is_paid(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    purchase = await ledger.expense(107_400, "CARD", category_id=ledger.shopping)
    assert purchase["from_account_id"] == ledger.card
    assert (await ledger.balances())["card"] == -107_400  # money owed on the card
    await ledger.transfer(ledger.bank, ledger.card, 107_400, description="Card bill")
    b = await ledger.balances()
    assert (b["card"], b["bank"]) == (0, -107_400)
    assert await spending(admin_conn) == 107_400


async def test_the_plan_demo_scenario(ledger: Ledger, admin_conn: asyncpg.Connection) -> None:
    await ledger.transfer(ledger.bank, ledger.cash, 1_000_000)  # ATM
    await ledger.expense(50_000, "CASH")
    await ledger.expense(107_400, "CARD", category_id=ledger.shopping)
    await ledger.transfer(ledger.bank, ledger.card, 107_400)  # bill
    b = await ledger.balances()
    assert (b["bank"], b["cash"], b["card"], b["investments"]) == (-1_107_400, 950_000, 0, 0)
    assert await spending(admin_conn) == 157_400


async def test_investment_moves_money_and_is_not_spending(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    r = await ledger.api.put(
        f"{API}/investments/{new_id()}",
        headers=ledger.headers,
        json={
            "to_account_id": ledger.investments,
            "payment_method": "UPI",
            "amount_paise": 500_000,
            "occurred_on": "2026-08-05",
            "category_id": ledger.sip,
            "description": "SIP",
        },
    )
    assert r.status_code == 201, r.text
    assert (r.json()["type"], r.json()["from_account_id"]) == ("INVESTMENT", ledger.bank)
    b = await ledger.balances()
    assert (b["bank"], b["investments"]) == (-500_000, 500_000)
    assert await spending(admin_conn) == 0


async def test_investment_must_go_into_an_investment_account(ledger: Ledger) -> None:
    r = await ledger.put(
        {
            "type": "INVESTMENT",
            "amount_paise": 100,
            "occurred_on": "2026-08-05",
            "description": "x",
            "from_account_id": ledger.bank,
            "to_account_id": ledger.cash,
        }
    )
    assert (r.status_code, r.json()["code"]) == (422, "INVESTMENT_ACCOUNT_REQUIRED")


async def test_investment_category_must_be_investment_kind(ledger: Ledger) -> None:
    r = await ledger.put(
        {
            "type": "INVESTMENT",
            "amount_paise": 100,
            "occurred_on": "2026-08-05",
            "description": "x",
            "payment_method": "UPI",
            "to_account_id": ledger.investments,
            "category_id": ledger.food,
        }
    )
    assert (r.status_code, r.json()["code"]) == (422, "CATEGORY_KIND_MISMATCH")


async def test_income_lands_in_the_inferred_or_chosen_account(ledger: Ledger) -> None:
    src = await ledger.api.put(
        f"{API}/income-sources/{new_id()}",
        headers=ledger.headers,
        json={"name": "Salary", "default_account_id": ledger.bank},
    )
    via_source = await ledger.api.put(
        f"{API}/income/{new_id()}",
        headers=ledger.headers,
        json={
            "income_source_id": src.json()["id"],
            "amount_paise": 9_000_000,
            "occurred_on": "2026-08-01",
        },
    )
    via_method = await ledger.api.put(
        f"{API}/income/{new_id()}",
        headers=ledger.headers,
        json={"payment_method": "CASH", "amount_paise": 20_000, "occurred_on": "2026-08-02"},
    )
    assert via_source.json()["to_account_id"] == ledger.bank
    assert via_method.json()["to_account_id"] == ledger.cash
    assert (await ledger.balances())["bank"] == 9_000_000


async def test_income_without_any_account_hint_is_rejected(ledger: Ledger) -> None:
    r = await ledger.api.put(
        f"{API}/income/{new_id()}",
        headers=ledger.headers,
        json={"amount_paise": 100, "occurred_on": "2026-08-02"},
    )
    assert (r.status_code, r.json()["code"], r.json()["field"]) == (
        422,
        "LEDGER_INVALID_SHAPE",
        "to_account_id",
    )


async def test_transfer_to_the_same_account_is_rejected(ledger: Ledger) -> None:
    r = await ledger.api.put(
        f"{API}/transfers/{new_id()}",
        headers=ledger.headers,
        json={
            "from_account_id": ledger.bank,
            "to_account_id": ledger.bank,
            "amount_paise": 100,
            "occurred_on": "2026-08-01",
        },
    )
    assert (r.status_code, r.json()["code"]) == (422, "LEDGER_INVALID_TRANSFER")


async def test_deleted_transactions_leave_the_balance(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    tx = await ledger.expense(45_000)
    r = await ledger.api.delete(f"{API}/transactions/{tx['id']}", headers=ledger.headers)
    assert r.status_code == 204
    assert (await ledger.balances())["bank"] == 0
    assert await spending(admin_conn) == 0
    gone = await ledger.api.get(f"{API}/transactions/{tx['id']}", headers=ledger.headers)
    assert gone.status_code == 404


# ---- refunds ---------------------------------------------------------------------------------


async def refund(
    ledger: Ledger, original: str, amount: int, refund_id: str | None = None
) -> httpx.Response:
    return await ledger.api.put(
        f"{API}/transactions/{original}/refunds/{refund_id or new_id()}",
        headers=ledger.headers,
        json={"amount_paise": amount, "occurred_on": "2026-08-20"},
    )


async def test_partial_refund_reduces_spending_and_defaults_from_the_original(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    order = await ledger.expense(31_200, "CARD", category_id=ledger.shopping)
    r = await refund(ledger, order["id"], 9_000)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["type"] == "REFUND"
    assert body["to_account_id"] == ledger.card  # back to the card that paid
    assert body["category_id"] == ledger.shopping
    assert body["payment_method"] == "CARD"
    assert body["refund_of_transaction_id"] == order["id"]
    assert (await ledger.balances())["card"] == -22_200
    assert await spending(admin_conn) == 22_200


async def test_refunds_cannot_exceed_the_original(ledger: Ledger) -> None:
    order = await ledger.expense(31_200, "CARD")
    assert (await refund(ledger, order["id"], 20_000)).status_code == 201
    too_much = await refund(ledger, order["id"], 11_201)
    assert too_much.status_code == 422
    assert too_much.json()["code"] == "REFUND_EXCEEDS_ORIGINAL"
    assert too_much.json()["remaining_paise"] == 11_200
    assert (await refund(ledger, order["id"], 11_200)).status_code == 201


async def test_editing_a_refund_counts_only_the_other_refunds(ledger: Ledger) -> None:
    order = await ledger.expense(10_000, "CARD")
    refund_id = new_id()
    await refund(ledger, order["id"], 6_000, refund_id)
    raised = await refund(ledger, order["id"], 10_000, refund_id)  # replace 6000 with 10000
    assert raised.status_code == 200


async def test_only_live_expenses_can_be_refunded(ledger: Ledger) -> None:
    income = await ledger.api.put(
        f"{API}/income/{new_id()}",
        headers=ledger.headers,
        json={"payment_method": "UPI", "amount_paise": 100, "occurred_on": "2026-08-01"},
    )
    for target in (income.json()["id"], new_id()):
        assert (await refund(ledger, target, 50)).json()["code"] == "REFUND_TARGET_INVALID"
    order = await ledger.expense(1_000)
    await ledger.api.delete(f"{API}/transactions/{order['id']}", headers=ledger.headers)
    assert (await refund(ledger, order["id"], 50)).json()["code"] == "REFUND_TARGET_INVALID"


async def test_an_expense_with_refunds_is_protected(ledger: Ledger) -> None:
    order = await ledger.expense(10_000, "CARD")
    await refund(ledger, order["id"], 4_000)
    url = f"{API}/transactions/{order['id']}"
    delete = await ledger.api.delete(url, headers=ledger.headers)
    shrink = await ledger.api.patch(url, headers=ledger.headers, json={"amount_paise": 3_999})
    retype = await ledger.api.patch(
        url,
        headers=ledger.headers,
        json={"type": "TRANSFER", "to_account_id": ledger.bank, "category_id": None},
    )
    assert (delete.status_code, delete.json()["code"]) == (409, "TRANSACTION_HAS_REFUNDS")
    assert (shrink.status_code, shrink.json()["code"]) == (422, "REFUND_EXCEEDS_ORIGINAL")
    assert (retype.status_code, retype.json()["code"]) == (409, "TRANSACTION_HAS_REFUNDS")
    ok = await ledger.api.patch(url, headers=ledger.headers, json={"amount_paise": 4_000})
    assert ok.status_code == 200


async def test_refund_through_the_generic_endpoint_needs_an_account(ledger: Ledger) -> None:
    r = await ledger.put(
        {
            "type": "REFUND",
            "amount_paise": 100,
            "occurred_on": "2026-08-01",
            "description": "cashback",
            "category_id": ledger.food,
            "payment_method": "CARD",
        }
    )
    assert r.status_code == 201  # standalone refund (no original), account from CARD default
    assert r.json()["to_account_id"] == ledger.card
