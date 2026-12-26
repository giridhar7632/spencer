"""Recurring rules through the API and the worker (plan sections 14 and 20)."""

import asyncio
from datetime import date, timedelta
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI

from app.modules.jobs.queue import JobQueue
from app.worker import Worker, noon_utc, run_once
from tests.helpers import new_id
from tests.ledger_setup import Ledger

pytestmark = pytest.mark.integration

RULES = "/api/v1/recurring"


def sip(ledger: Ledger, **kw: Any) -> dict[str, Any]:
    return {
        "type": "INVESTMENT",
        "amount_paise": 500_000,
        "description": "SIP",
        "category_id": ledger.sip,
        "payment_method": "UPI",
        "to_account_id": ledger.investments,
        "frequency": "MONTHLY",
        "day_of_month": 5,
        "start_on": "2027-01-01",
        "next_occurrence_on": "2027-01-05",
        "approval_mode": "AUTO",
        **kw,
    }


def loan(ledger: Ledger, **kw: Any) -> dict[str, Any]:
    return {
        "type": "EXPENSE",
        "amount_paise": 2_500_000,
        "description": "Mom Home Loan EMI",
        "category_id": ledger.food,
        "payment_method": "UPI",
        "frequency": "MONTHLY",
        "day_of_month": 10,
        "start_on": "2027-01-01",
        "next_occurrence_on": "2027-01-10",
        "approval_mode": "REQUIRE_APPROVAL",
        **kw,
    }


async def put_rule(
    ledger: Ledger, body: dict[str, Any], rule_id: str | None = None
) -> dict[str, Any]:
    r = await ledger.api.put(f"{RULES}/{rule_id or new_id()}", headers=ledger.headers, json=body)
    assert r.status_code in (200, 201), r.text
    return dict(r.json())


async def occurrences(conn: asyncpg.Connection, rule_id: str) -> list[tuple[str, str]]:
    rows = await conn.fetch(
        "SELECT recurrence_occurrence_on::text AS on, status FROM app.transactions"
        " WHERE recurring_transaction_id = $1 ORDER BY 1",
        rule_id,
    )
    return [(r["on"], r["status"]) for r in rows]


async def test_the_plans_demo(
    ledger: Ledger, api_app: FastAPI, admin_conn: asyncpg.Connection
) -> None:
    """SIP monthly on the 5th (auto) and the home loan (needs approval); move the clock forward."""
    s = await put_rule(ledger, sip(ledger))
    loan_rule = await put_rule(ledger, loan(ledger))
    assert s["from_account_id"] == ledger.bank  # inferred from UPI's default account

    result = await run_once(api_app.state.engine, noon_utc(date(2027, 1, 12)))
    assert result["scheduled"] == 1 and result["ran"] == 1
    assert await occurrences(admin_conn, s["id"]) == [("2027-01-05", "POSTED")]
    assert await occurrences(admin_conn, loan_rule["id"]) == [("2027-01-10", "PENDING_APPROVAL")]

    summary = (
        await ledger.api.get("/api/v1/analytics/summary?month=2027-01", headers=ledger.headers)
    ).json()
    assert (summary["investments_paise"], summary["expenses_paise"]) == (
        500_000,
        0,
    )  # pending isn't counted
    pending = (
        await ledger.api.get("/api/v1/transactions?status=PENDING_APPROVAL", headers=ledger.headers)
    ).json()["items"]
    assert [p["description"] for p in pending] == ["Mom Home Loan EMI"]

    r = await ledger.api.post(
        f"/api/v1/transactions/{pending[0]['id']}/approve", headers=ledger.headers
    )
    assert r.status_code == 200 and r.json()["status"] == "POSTED"
    summary = (
        await ledger.api.get("/api/v1/analytics/summary?month=2027-01", headers=ledger.headers)
    ).json()
    assert summary["expenses_paise"] == 2_500_000
    again = await ledger.api.post(
        f"/api/v1/transactions/{pending[0]['id']}/approve", headers=ledger.headers
    )
    assert again.json()["code"] == "NOT_PENDING_APPROVAL"

    rules = {r["id"]: r for r in (await ledger.api.get(RULES, headers=ledger.headers)).json()}
    assert rules[s["id"]]["next_occurrence_on"] == "2027-02-05"


async def test_materializing_twice_creates_one_row(
    ledger: Ledger, api_app: FastAPI, admin_conn: asyncpg.Connection
) -> None:
    s = await put_rule(ledger, sip(ledger))
    await run_once(api_app.state.engine, noon_utc(date(2027, 3, 6)))
    first = await occurrences(admin_conn, s["id"])
    assert [o for o, _ in first] == ["2027-01-05", "2027-02-05", "2027-03-05"]
    # Rewind the cache, as a phone that hasn't heard of the server's run would: still one row each.
    await admin_conn.execute(
        "UPDATE app.recurring_transactions SET next_occurrence_on = '2027-01-05'"
    )
    await run_once(api_app.state.engine, noon_utc(date(2027, 3, 6)))
    assert await occurrences(admin_conn, s["id"]) == first


async def test_skip_prevents_regeneration(
    ledger: Ledger, api_app: FastAPI, admin_conn: asyncpg.Connection
) -> None:
    rule = await put_rule(ledger, loan(ledger))
    await run_once(api_app.state.engine, noon_utc(date(2027, 1, 10)))
    tx_id = await admin_conn.fetchval(
        "SELECT id::text FROM app.transactions WHERE recurring_transaction_id = $1", rule["id"]
    )
    r = await ledger.api.post(f"/api/v1/transactions/{tx_id}/skip", headers=ledger.headers)
    assert r.json()["status"] == "SKIPPED"
    await admin_conn.execute(
        "UPDATE app.recurring_transactions SET next_occurrence_on = '2027-01-10'"
    )
    await run_once(api_app.state.engine, noon_utc(date(2027, 1, 11)))
    assert await occurrences(admin_conn, rule["id"]) == [("2027-01-10", "SKIPPED")]


async def test_pause_and_resume_do_not_backfill(
    ledger: Ledger,
    api_app: FastAPI,
    admin_conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rule = await put_rule(ledger, sip(ledger))
    paused = (await ledger.api.post(f"{RULES}/{rule['id']}/pause", headers=ledger.headers)).json()
    assert paused["is_active"] is False
    assert (
        await ledger.api.get(f"{RULES}/{rule['id']}/preview", headers=ledger.headers)
    ).json() == {"dates": []}
    await run_once(api_app.state.engine, noon_utc(date(2027, 4, 1)))
    assert await occurrences(admin_conn, rule["id"]) == []

    # Resume "on" 2027-04-01: the next one is April 5th, not January.
    import app.modules.recurring.service as service

    monkeypatch.setattr(service, "utcnow", lambda: noon_utc(date(2027, 4, 1)))
    resumed = (await ledger.api.post(f"{RULES}/{rule['id']}/resume", headers=ledger.headers)).json()
    assert resumed["next_occurrence_on"] == "2027-04-05"
    preview = (
        await ledger.api.get(f"{RULES}/{rule['id']}/preview?count=3", headers=ledger.headers)
    ).json()
    assert preview == {"dates": ["2027-04-05", "2027-05-05", "2027-06-05"]}
    await run_once(api_app.state.engine, noon_utc(date(2027, 4, 6)))
    assert await occurrences(admin_conn, rule["id"]) == [("2027-04-05", "POSTED")]


async def test_editing_a_rule_changes_the_future_only(
    ledger: Ledger,
    api_app: FastAPI,
    admin_conn: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rule = await put_rule(ledger, sip(ledger))
    await run_once(api_app.state.engine, noon_utc(date(2027, 1, 6)))
    import app.modules.recurring.service as service

    monkeypatch.setattr(service, "utcnow", lambda: noon_utc(date(2027, 1, 6)))
    body = sip(ledger, amount_paise=700_000, day_of_month=20)
    del body["next_occurrence_on"]  # a person editing in the app doesn't send the cache
    edited = await put_rule(ledger, body, rule["id"])
    assert edited["next_occurrence_on"] == "2027-01-20"
    await run_once(api_app.state.engine, noon_utc(date(2027, 1, 21)))
    amounts = await admin_conn.fetch(
        "SELECT occurred_on::text AS d, amount_paise FROM app.transactions"
        " WHERE recurring_transaction_id = $1 ORDER BY 1",
        rule["id"],
    )
    assert [(r["d"], r["amount_paise"]) for r in amounts] == [
        ("2027-01-05", 500_000),
        ("2027-01-20", 700_000),
    ]


async def test_rules_follow_ledger_rules(ledger: Ledger) -> None:
    r = await ledger.api.put(
        f"{RULES}/{new_id()}", headers=ledger.headers, json=sip(ledger, to_account_id=ledger.cash)
    )
    assert r.json()["code"] == "INVESTMENT_ACCOUNT_REQUIRED"
    r = await ledger.api.put(
        f"{RULES}/{new_id()}", headers=ledger.headers, json=sip(ledger, day_of_month=None)
    )
    assert r.status_code == 422


async def test_two_workers_never_take_the_same_job(api_app: FastAPI) -> None:
    queue = JobQueue(api_app.state.engine)
    for i in range(20):
        assert await queue.enqueue("noop", {"i": i})
    a, b = Worker(api_app.state.engine, "a"), Worker(api_app.state.engine, "b")

    async def drain(w: Worker) -> list[int]:
        taken = []
        while (job := await w.queue.claim(w.id)) is not None:
            taken.append(job.id)
            await w.queue.complete(job.id, w.id)
        return taken

    got_a, got_b = await asyncio.gather(drain(a), drain(b))
    assert len(got_a) + len(got_b) == 20 and not set(got_a) & set(got_b)


async def test_dedupe_keys_and_reaping(api_app: FastAPI, admin_conn: asyncpg.Connection) -> None:
    queue = JobQueue(api_app.state.engine)
    assert await queue.enqueue("noop", dedupe_key="k") is True
    assert await queue.enqueue("noop", dedupe_key="k") is False  # one live job per key
    job = await queue.claim("w1")
    assert job is not None
    assert await queue.enqueue("noop", dedupe_key="k") is False  # still live while running

    # The worker went silent: its job goes back to the queue and another worker takes it.
    await admin_conn.execute("UPDATE app.jobs SET heartbeat_at = now() - interval '10 minutes'")
    assert await queue.reap(timedelta(minutes=2)) == 1
    assert await queue.heartbeat(job.id, "w1") is False  # no longer w1's
    retaken = await queue.claim("w2")
    assert retaken is not None and retaken.id == job.id and retaken.attempts == 2
    assert await queue.complete(job.id, "w2")
    assert await queue.enqueue("noop", dedupe_key="k") is True  # finished jobs don't block


async def test_a_failing_job_retries_then_fails(
    api_app: FastAPI, admin_conn: asyncpg.Connection
) -> None:
    queue = JobQueue(api_app.state.engine)
    await queue.enqueue("unknown_kind")
    worker = Worker(api_app.state.engine, "w")
    await admin_conn.execute("UPDATE app.jobs SET max_attempts = 2")
    assert await worker.work() == 1
    row = await admin_conn.fetchrow("SELECT status, attempts, last_error FROM app.jobs")
    assert (row["status"], row["attempts"]) == ("queued", 1) and "no handler" in row["last_error"]
    await admin_conn.execute("UPDATE app.jobs SET run_at = now()")
    await worker.work()
    assert await admin_conn.fetchval("SELECT status FROM app.jobs") == "failed"
