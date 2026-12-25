"""A signed-in user with the onboarding setup: bank, card, cash, investments + defaults."""

from dataclasses import dataclass
from typing import Any

import asyncpg
import httpx

from tests.helpers import account, category, new_id

API = "/api/v1"


@dataclass
class Ledger:
    api: httpx.AsyncClient
    headers: dict[str, str]
    bank: str
    card: str
    cash: str
    investments: str
    food: str
    transport: str
    shopping: str
    sip: str  # INVESTMENT-kind category

    async def put(self, body: dict[str, Any], tx_id: str | None = None) -> httpx.Response:
        return await self.api.put(
            f"{API}/transactions/{tx_id or new_id()}", headers=self.headers, json=body
        )

    async def ok(self, body: dict[str, Any], tx_id: str | None = None) -> dict[str, Any]:
        r = await self.put(body, tx_id)
        assert r.status_code in (200, 201), r.text
        return dict(r.json())

    async def expense(self, amount: int, method: str = "UPI", **kw: Any) -> dict[str, Any]:
        body = {
            "type": "EXPENSE",
            "amount_paise": amount,
            "occurred_on": "2026-08-15",
            "description": "expense",
            "category_id": self.food,
            "payment_method": method,
        }
        return await self.ok(body | kw)

    async def transfer(self, frm: str, to: str, amount: int, **kw: Any) -> dict[str, Any]:
        body = {"from_account_id": frm, "to_account_id": to, "amount_paise": amount}
        r = await self.api.put(
            f"{API}/transfers/{new_id()}",
            headers=self.headers,
            json=body | {"occurred_on": "2026-08-15"} | kw,
        )
        assert r.status_code == 201, r.text
        return dict(r.json())

    async def balances(self, **params: str) -> dict[str, int]:
        r = await self.api.get(f"{API}/accounts/balances", headers=self.headers, params=params)
        assert r.status_code == 200, r.text
        names = {
            self.bank: "bank",
            self.card: "card",
            self.cash: "cash",
            self.investments: "investments",
        }
        return {
            names.get(a["account_id"], a["name"]): a["balance_paise"] for a in r.json()["accounts"]
        }


async def make_ledger(api: httpx.AsyncClient, headers: dict[str, str]) -> Ledger:
    async def acct(name: str, kind: str) -> str:
        r = await api.put(f"{API}/accounts/{new_id()}", headers=headers, json=account(name, kind))
        assert r.status_code == 201, r.text
        return str(r.json()["id"])

    async def cat(name: str, kind: str = "EXPENSE") -> str:
        r = await api.put(
            f"{API}/categories/{new_id()}", headers=headers, json=category(name, kind)
        )
        assert r.status_code == 201, r.text
        return str(r.json()["id"])

    bank, card = await acct("HDFC Savings", "BANK"), await acct("Axis Card", "CREDIT_CARD")
    cash, inv = await acct("Cash Wallet", "CASH"), await acct("Mutual Funds", "INVESTMENT")
    r = await api.put(
        f"{API}/settings/payment-defaults",
        headers=headers,
        json={
            "defaults": [
                {"payment_method": "UPI", "account_id": bank},
                {"payment_method": "CARD", "account_id": card},
                {"payment_method": "CASH", "account_id": cash},
            ]
        },
    )
    assert r.status_code == 200, r.text
    return Ledger(
        api,
        headers,
        bank,
        card,
        cash,
        inv,
        food=await cat("Food"),
        transport=await cat("Transport"),
        shopping=await cat("Shopping"),
        sip=await cat("Investment", "INVESTMENT"),
    )


async def spending(conn: asyncpg.Connection) -> int:
    """Net spending straight from the ledger (analytics proper arrives in Task 5)."""
    value = await conn.fetchval(
        "SELECT COALESCE(SUM(CASE type WHEN 'EXPENSE' THEN amount_paise "
        "WHEN 'REFUND' THEN -amount_paise ELSE 0 END), 0) "
        "FROM app.transactions WHERE deleted_at IS NULL AND status = 'POSTED'"
    )
    return int(value)
