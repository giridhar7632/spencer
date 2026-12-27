"""Every shared fixture, through the real HTTP API. The mobile app runs the same files."""

import uuid
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest

from app.modules.analytics.periods import Month
from tests.analytics.fixture_loader import fixture_paths, load, seed

pytestmark = pytest.mark.integration

SUMMARY_FIELDS = (
    "income_paise",
    "expenses_paise",
    "expense_gross_paise",
    "refunds_paise",
    "investments_paise",
    "savings_paise",
    "savings_rate_bps",
    "net_cash_flow_paise",
)


def test_fixtures_exist() -> None:
    assert len(fixture_paths()) >= 6


@pytest.mark.parametrize("path", fixture_paths(), ids=lambda p: p.stem)
async def test_fixture(
    path: Path,
    api: httpx.AsyncClient,
    as_user: Any,
    admin_conn: asyncpg.Connection,
) -> None:
    fixture = load(path)
    headers = as_user("golden")
    me = (await api.get("/api/v1/me", headers=headers)).json()
    ids = await seed(admin_conn, uuid.UUID(me["id"]), fixture)
    names = {str(v): k for k, v in ids.items()}

    for month, expected in fixture["expected"].items():
        params = {"month": month}
        if "summary" in expected:
            r = await api.get("/api/v1/analytics/summary", headers=headers, params=params)
            body = r.json()
            assert {f: body[f] for f in SUMMARY_FIELDS} == expected["summary"], month

        if "categories" in expected:
            period = Month.parse(month)
            r = await api.get(
                "/api/v1/analytics/categories",
                headers=headers,
                params={"from": str(period.start), "to": str(period.last_day)},
            )
            got = [
                {
                    "category": names.get(str(i["category_id"])) if i["category_id"] else None,
                    "amount_paise": i["amount_paise"],
                    "count": i["count"],
                    "share_bps": i["share_bps"],
                }
                for i in r.json()["items"]
            ]
            assert got == expected["categories"], month

        if "payment_methods" in expected:
            r = await api.get("/api/v1/analytics/payment-methods", headers=headers, params=params)
            got = [
                {k: i[k] for k in ("payment_method", "amount_paise", "count", "share_bps")}
                for i in r.json()["items"]
            ]
            assert got == expected["payment_methods"], month

        if "cash" in expected:
            r = await api.get("/api/v1/analytics/cash", headers=headers, params=params)
            body = r.json()
            assert {k: body[k] for k in expected["cash"]} == expected["cash"], month

        if "credit_cards" in expected:
            r = await api.get("/api/v1/analytics/credit-cards", headers=headers, params=params)
            body = r.json()
            got = {k: body[k] for k in expected["credit_cards"]}
            assert got == expected["credit_cards"], month
        if "accounts" in expected:
            r = await api.get("/api/v1/analytics/accounts", headers=headers, params=params)
            got = [
                {
                    "account": names.get(str(i["account_id"])) if i["account_id"] else None,
                    "amount_paise": i["amount_paise"],
                    "count": i["count"],
                    "share_bps": i["share_bps"],
                }
                for i in r.json()["items"]
            ]
            assert got == expected["accounts"], month
