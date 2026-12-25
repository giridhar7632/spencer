"""Plan section 15: live aggregation must stay under 150 ms at heavy-user volume.

10,000 transactions is about three years for a heavy user. If this fails, the plan's fallback
is a `monthly_rollups` table; until then nothing is pre-aggregated.
"""

import time
import uuid
from datetime import UTC, date, datetime, timedelta

import asyncpg
import httpx
import pytest

pytestmark = pytest.mark.integration

ROWS = 10_000
BUDGET_MS = 150.0
ENDPOINTS = [
    "/api/v1/analytics/summary?month=2026-08",
    "/api/v1/analytics/categories?from=2026-08-01&to=2026-08-31",
    "/api/v1/analytics/payment-methods?month=2026-08",
    "/api/v1/analytics/accounts?month=2026-08",
    "/api/v1/analytics/trends?months=36&until=2026-08",
    "/api/v1/analytics/cash?month=2026-08",
    "/api/v1/analytics/credit-cards?month=2026-08",
    "/api/v1/analytics/compare?month=2026-08",
    "/api/v1/reports/monthly/2026-08",
]


async def seed_volume(conn: asyncpg.Connection, user_id: uuid.UUID) -> None:
    bank, card, cash = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for account_id, kind in ((bank, "BANK"), (card, "CREDIT_CARD"), (cash, "CASH")):
        await conn.execute(
            "INSERT INTO app.accounts (id, user_id, server_seq, client_updated_at, name, type)"
            " VALUES ($1, $2, 1, now(), $3, $3)",
            account_id,
            user_id,
            kind,
        )
    categories = [uuid.uuid4() for _ in range(13)]
    for i, category_id in enumerate(categories):
        await conn.execute(
            "INSERT INTO app.categories (id, user_id, server_seq, client_updated_at, name, kind)"
            " VALUES ($1, $2, 1, now(), $3, 'EXPENSE')",
            category_id,
            user_id,
            f"Category {i}",
        )
    methods = [("UPI", bank), ("CARD", card), ("CASH", cash)]
    start = date(2023, 9, 1)
    now = datetime.now(UTC)
    rows = []
    for i in range(ROWS):
        method, account = methods[i % 3]
        rows.append(
            (
                uuid.uuid4(),
                user_id,
                i + 1,
                "EXPENSE",
                10_000 + (i * 7919) % 500_000,
                start + timedelta(days=(i * 1096) // ROWS),
                "seed",
                categories[i % 13],
                method,
                account,
                "MANUAL",
                now,
            )
        )
    await conn.copy_records_to_table(
        "transactions",
        schema_name="app",
        records=rows,
        columns=[
            "id",
            "user_id",
            "server_seq",
            "type",
            "amount_paise",
            "occurred_on",
            "description",
            "category_id",
            "payment_method",
            "from_account_id",
            "source",
            "client_updated_at",
        ],
    )
    await conn.execute("ANALYZE app.transactions")


async def test_endpoints_stay_under_budget_at_10k_rows(
    api: httpx.AsyncClient, as_user: object, admin_conn: asyncpg.Connection
) -> None:
    headers = as_user("heavy")  # type: ignore[operator]
    me = (await api.get("/api/v1/me", headers=headers)).json()
    await seed_volume(admin_conn, uuid.UUID(me["id"]))
    assert await admin_conn.fetchval("SELECT count(*) FROM app.transactions") == ROWS

    timings: dict[str, float] = {}
    for url in ENDPOINTS:
        r = await api.get(url, headers=headers)  # warm-up (connections, plan cache)
        assert r.status_code == 200, r.text
        samples = []
        for _ in range(5):
            started = time.perf_counter()
            r = await api.get(url, headers=headers)
            samples.append((time.perf_counter() - started) * 1000)
            assert r.status_code == 200
        timings[url] = sorted(samples)[len(samples) // 2]  # median

    slow = {url: round(ms, 1) for url, ms in timings.items() if ms > BUDGET_MS}
    print({url.split("/api/v1/")[1]: round(ms, 1) for url, ms in timings.items()})
    assert slow == {}, f"over {BUDGET_MS} ms: {slow}"


async def test_monthly_queries_use_the_user_date_index(
    api: httpx.AsyncClient, as_user: object, admin_conn: asyncpg.Connection
) -> None:
    headers = as_user("planner")  # type: ignore[operator]
    me = (await api.get("/api/v1/me", headers=headers)).json()
    user_id = uuid.UUID(me["id"])
    await seed_volume(admin_conn, user_id)
    await admin_conn.execute("SET enable_seqscan = off")  # make the planner reveal its index choice
    plan = "\n".join(
        r[0]
        for r in await admin_conn.fetch(
            "EXPLAIN SELECT sum(amount_paise) FROM app.transactions t WHERE t.user_id = $1"
            " AND t.deleted_at IS NULL AND t.status = 'POSTED'"
            " AND t.occurred_on >= '2026-08-01' AND t.occurred_on < '2026-09-01'",
            user_id,
        )
    )
    await admin_conn.execute("RESET enable_seqscan")
    assert "ix_transactions_user_date" in plan, plan
