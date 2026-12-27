"""Export and account deletion (plan section 21)."""

import csv
import io
import json
import uuid
import zipfile
from collections.abc import Callable
from typing import Any

import asyncpg
import httpx
import pytest
from fastapi import FastAPI

from app.modules.privacy.deletion import SupabaseAdmin
from app.worker import run_once
from tests.helpers import new_id
from tests.ledger_setup import Ledger, make_ledger

pytestmark = pytest.mark.integration

EXPORT = "/api/v1/me/export"
ENTITY_FILES = {
    "accounts.csv",
    "payment_method_defaults.csv",
    "categories.csv",
    "trips.csv",
    "income_sources.csv",
    "recurring_transactions.csv",
    "transactions.csv",
}


async def fill(ledger: Ledger) -> dict[str, Any]:
    """One of everything, plus a description a spreadsheet would run as a formula."""
    api, h = ledger.api, ledger.headers
    trip = (await api.put(f"/api/v1/trips/{new_id()}", headers=h, json={"name": "Goa"})).json()
    salary = (
        await api.put(f"/api/v1/income-sources/{new_id()}", headers=h, json={"name": "Salary"})
    ).json()
    tx = await ledger.expense(45_000, description="=HYPERLINK(evil)", trip_id=trip["id"])
    gone = await ledger.expense(10_000, description="deleted one")
    await api.delete(f"/api/v1/transactions/{gone['id']}", headers=h)
    rule = {
        "type": "EXPENSE",
        "amount_paise": 100_000,
        "description": "Rent",
        "category_id": ledger.food,
        "payment_method": "UPI",
        "frequency": "MONTHLY",
        "day_of_month": 1,
        "start_on": "2026-08-01",
        "next_occurrence_on": "2026-09-01",
        "approval_mode": "AUTO",
    }
    r = await api.put(f"/api/v1/recurring/{new_id()}", headers=h, json=rule)
    assert r.status_code == 201, r.text
    return {"tx": tx, "gone": gone, "trip": trip, "salary": salary}


def unzip(body: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        return {name: z.read(name) for name in z.namelist()}


async def test_export_contains_every_entity_and_escapes_cells(ledger: Ledger) -> None:
    made = await fill(ledger)
    r = await ledger.api.get(EXPORT, headers=ledger.headers)
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"
    assert r.headers["content-disposition"].startswith('attachment; filename="spencer-export-')
    files = unzip(r.content)
    assert set(files) == {"README.txt", "profile.json", "data.json", *ENTITY_FILES}

    data = json.loads(files["data.json"])
    assert {k: len(v) for k, v in data.items()} == {
        "account": 4,
        "payment_method_default": 3,
        "category": 4,
        "trip": 1,
        "income_source": 1,
        "recurring_transaction": 1,
        "transaction": 1,  # the deleted one is not exported
    }
    (tx,) = data["transaction"]
    assert (tx["id"], tx["amount_paise"], tx["description"]) == (
        made["tx"]["id"],
        45_000,
        "=HYPERLINK(evil)",  # JSON keeps the exact value
    )
    rows = list(csv.DictReader(io.StringIO(files["transactions.csv"].decode())))
    assert rows[0]["description"] == "'=HYPERLINK(evil)"  # the spreadsheet copy is defused
    assert rows[0]["amount_paise"] == "45000"
    assert next(iter(rows[0])) == "id"
    profile = json.loads(files["profile.json"])
    assert profile["email"] == "alice@example.com"


async def test_export_holds_only_your_rows(
    ledger: Ledger, api: httpx.AsyncClient, as_user: Callable[[str], dict[str, str]]
) -> None:
    await fill(ledger)
    bob = await make_ledger(api, as_user("bob"))
    data = json.loads(unzip((await api.get(EXPORT, headers=bob.headers)).content)["data.json"])
    assert len(data["transaction"]) == 0 and len(data["account"]) == 4


async def user_rows(conn: asyncpg.Connection, user_id: str) -> dict[str, int]:
    """Rows per table that carry this user's id (every table with a user_id column)."""
    tables = await conn.fetch(
        "SELECT table_name FROM information_schema.columns"
        " WHERE table_schema = 'app' AND column_name = 'user_id'"
        "   AND table_name IN (SELECT table_name FROM information_schema.tables"
        "                       WHERE table_schema = 'app' AND table_type = 'BASE TABLE')"
    )
    counts = {}
    for t in tables:
        name = t["table_name"]
        counts[name] = await conn.fetchval(
            f"SELECT count(*) FROM app.{name} WHERE user_id = $1",  # noqa: S608 - catalog names
            uuid.UUID(user_id),
        )
    return counts


class FakeSupabase:
    def __init__(self, status: int = 204) -> None:
        self.status = status
        self.deleted: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "DELETE"
        assert request.headers["authorization"] == "Bearer service-key"
        self.deleted.append(request.url.path.rsplit("/", 1)[-1])
        return httpx.Response(self.status)


async def test_deletion_removes_everything_for_that_user_only(
    ledger: Ledger,
    api: httpx.AsyncClient,
    as_user: Callable[[str], dict[str, str]],
    api_app: FastAPI,
    admin_conn: asyncpg.Connection,
) -> None:
    await fill(ledger)
    bob = await make_ledger(api, as_user("bob"))
    await bob.expense(5_000)
    alice_id = (await api.get("/api/v1/me", headers=ledger.headers)).json()["id"]
    bob_id = (await api.get("/api/v1/me", headers=bob.headers)).json()["id"]
    bob_before = await user_rows(admin_conn, bob_id)
    assert sum((await user_rows(admin_conn, alice_id)).values()) > 10

    r = await api.delete("/api/v1/me", headers=ledger.headers)
    assert r.status_code == 202
    # Sign-in stops at once, before the job has run.
    r = await api.get("/api/v1/me", headers=ledger.headers)
    assert (r.status_code, r.json()["code"]) == (403, "USER_DELETED")
    job = await admin_conn.fetchrow("SELECT kind, payload FROM app.jobs WHERE kind = 'delete_user'")
    assert job is not None and json.loads(job["payload"]) == {
        "user_id": alice_id,
        "auth_subject": "sub-alice",
    }

    supabase = FakeSupabase()
    async with httpx.AsyncClient(transport=httpx.MockTransport(supabase)) as client:
        admin = SupabaseAdmin("https://test.supabase.co", "service-key", client)
        result = await run_once(api_app.state.engine, supabase_admin=admin)
    assert result["ran"] == 1
    assert supabase.deleted == ["sub-alice"]
    assert (
        await admin_conn.fetchval(
            "SELECT count(*) FROM app.users WHERE id = $1", uuid.UUID(alice_id)
        )
        == 0
    )
    assert set((await user_rows(admin_conn, alice_id)).values()) == {0}
    assert await user_rows(admin_conn, bob_id) == bob_before  # nobody else touched

    # Idempotent: running the deletion again is harmless (Supabase already answers 404).
    from app.modules.privacy.deletion import run_deletion

    gone = FakeSupabase(status=404)
    async with httpx.AsyncClient(transport=httpx.MockTransport(gone)) as client:
        admin = SupabaseAdmin("https://test.supabase.co", "service-key", client)
        purged = await run_deletion(api_app.state.engine, uuid.UUID(alice_id), "sub-alice", admin)
    assert purged == 0 and gone.deleted == ["sub-alice"]


async def test_a_failed_supabase_call_retries_the_job(
    ledger: Ledger, api_app: FastAPI, admin_conn: asyncpg.Connection
) -> None:
    await ledger.api.delete("/api/v1/me", headers=ledger.headers)
    async with httpx.AsyncClient(transport=httpx.MockTransport(FakeSupabase(500))) as client:
        admin = SupabaseAdmin("https://test.supabase.co", "service-key", client)
        await run_once(api_app.state.engine, supabase_admin=admin)
    status, attempts = await admin_conn.fetchrow(
        "SELECT status, attempts FROM app.jobs WHERE kind = 'delete_user'"
    )
    assert (status, attempts) == ("queued", 1)  # back in the queue with backoff
    assert (
        await admin_conn.fetchval("SELECT count(*) FROM app.users WHERE auth_subject = 'sub-alice'")
        == 0
    )


async def test_purge_refuses_a_live_user(ledger: Ledger, api_app: FastAPI) -> None:
    """The database function only removes accounts already marked deleted."""
    from app.modules.privacy.deletion import purge_user

    me = (await ledger.api.get("/api/v1/me", headers=ledger.headers)).json()
    assert await purge_user(api_app.state.engine, uuid.UUID(me["id"])) == 0
    assert (await ledger.api.get("/api/v1/me", headers=ledger.headers)).status_code == 200
