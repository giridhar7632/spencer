"""Random ledgers through the real API: balances must equal an independent recomputation."""

import uuid
from collections import defaultdict
from typing import Any

import asyncpg
import httpx
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.modules.transactions.domain import postings
from tests.helpers import new_id
from tests.ledger_setup import API, Ledger, make_ledger

pytestmark = pytest.mark.integration

ACCOUNT_KEYS = ["bank", "card", "cash"]
amounts = st.integers(min_value=1, max_value=5_000_000)


@st.composite
def operation(draw: st.DrawFn) -> dict[str, Any]:
    kind = draw(st.sampled_from(["expense", "income", "transfer", "investment", "delete"]))
    a, b = draw(st.lists(st.sampled_from(ACCOUNT_KEYS), min_size=2, max_size=2, unique=True))
    return {"kind": kind, "a": a, "b": b, "amount": draw(amounts), "day": draw(st.integers(1, 28))}


async def apply(ledger: Ledger, op: dict[str, Any], live: list[dict[str, Any]]) -> None:
    acct = {"bank": ledger.bank, "card": ledger.card, "cash": ledger.cash}
    common = {"amount_paise": op["amount"], "occurred_on": f"2026-08-{op['day']:02d}"}
    kind = op["kind"]
    if kind == "delete":
        if live:
            victim = live.pop(op["amount"] % len(live))
            r = await ledger.api.delete(
                f"{API}/transactions/{victim['id']}", headers=ledger.headers
            )
            assert r.status_code == 204
        return
    if kind == "expense":
        url, body = (
            f"{API}/transactions/{new_id()}",
            common
            | {
                "type": "EXPENSE",
                "description": "e",
                "category_id": ledger.food,
                "from_account_id": acct[op["a"]],
            },
        )
    elif kind == "income":
        url, body = f"{API}/income/{new_id()}", common | {"to_account_id": acct[op["a"]]}
    elif kind == "transfer":
        url, body = (
            f"{API}/transfers/{new_id()}",
            common
            | {
                "from_account_id": acct[op["a"]],
                "to_account_id": acct[op["b"]],
            },
        )
    else:
        url, body = (
            f"{API}/investments/{new_id()}",
            common
            | {
                "from_account_id": acct[op["a"]],
                "to_account_id": ledger.investments,
            },
        )
    r = await ledger.api.put(url, headers=ledger.headers, json=body)
    assert r.status_code == 201, r.text
    live.append(r.json())


@settings(
    max_examples=15,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(ops=st.lists(operation(), min_size=1, max_size=25))
async def test_balances_match_an_independent_recomputation(
    api: httpx.AsyncClient,
    jwt_factory: Any,
    admin_conn: asyncpg.Connection,
    ops: list[dict[str, Any]],
) -> None:
    # A fresh user per example keeps examples independent within one database.
    name = f"prop-{uuid.uuid4().hex[:8]}"
    headers = {"Authorization": f"Bearer {jwt_factory.token(name)}"}
    ledger = await make_ledger(api, headers)
    live: list[dict[str, Any]] = []
    for op in ops:
        await apply(ledger, op, live)

    expected: dict[str, int] = defaultdict(int)
    for tx in live:
        for account, delta in postings(
            tx["type"],
            uuid.UUID(tx["from_account_id"]) if tx["from_account_id"] else None,
            uuid.UUID(tx["to_account_id"]) if tx["to_account_id"] else None,
            tx["amount_paise"],
        ):
            expected[str(account)] += delta
    r = await api.get(f"{API}/accounts/balances", headers=headers)
    actual = {a["account_id"]: a["balance_paise"] for a in r.json()["accounts"]}
    assert {k: v for k, v in actual.items() if v} == {k: v for k, v in expected.items() if v}

    # Money only enters or leaves through income and expenses.
    income = sum(t["amount_paise"] for t in live if t["type"] == "INCOME")
    spent = sum(t["amount_paise"] for t in live if t["type"] == "EXPENSE")
    assert sum(actual.values()) == income - spent

    user_spending = await admin_conn.fetchval(
        "SELECT COALESCE(SUM(amount_paise), 0) FROM app.transactions t JOIN app.users u "
        "ON u.id = t.user_id WHERE u.auth_subject = $1 AND t.type = 'EXPENSE' "
        "AND t.deleted_at IS NULL",
        name,
    )
    assert user_spending == spent
