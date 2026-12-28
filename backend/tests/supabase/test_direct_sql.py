"""mobile/supabase/schema.sql against a real Postgres with a stand-in for Supabase's auth schema.

Calls run the way Supabase's API runs them: as the `authenticated` role, with the user's JWT
claims in `request.jwt.claims`. The results must match the Python server's sync protocol,
because the phone's sync engine is the same for both backends.
"""

import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import asyncpg
import pytest

pytestmark = pytest.mark.integration

SCHEMA = Path(__file__).resolve().parents[3] / "mobile" / "supabase" / "schema.sql"

# What Supabase provides before any project SQL runs (simplified to what the script uses).
SUPABASE_STUB = """
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
    CREATE ROLE authenticated NOLOGIN;
  END IF;
END $$;
DROP SCHEMA IF EXISTS auth CASCADE;
CREATE SCHEMA auth;
CREATE TABLE auth.users (id uuid PRIMARY KEY, email text);
CREATE FUNCTION auth.jwt() RETURNS jsonb LANGUAGE sql STABLE AS
  $$ SELECT coalesce(nullif(current_setting('request.jwt.claims', true), ''), '{}')::jsonb $$;
CREATE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql STABLE AS
  $$ SELECT nullif(auth.jwt() ->> 'sub', '')::uuid $$;
GRANT USAGE ON SCHEMA auth, public TO anon, authenticated;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA auth TO anon, authenticated;
"""

API_FUNCTIONS = (
    "sync_me()",
    "sync_push(jsonb)",
    "sync_pull(bigint, integer)",
    "delete_my_account()",
    "voice_begin(text, integer)",
    "voice_finish(bigint, text, integer, integer, integer, integer)",
)


@pytest.fixture
async def db(database_url: str, unmigrated_db: None) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(database_url.replace("+asyncpg", ""))
    await conn.execute(SUPABASE_STUB)
    await conn.execute(SCHEMA.read_text())
    yield conn
    for fn in API_FUNCTIONS:
        await conn.execute(f"DROP FUNCTION IF EXISTS public.{fn}")
    await conn.execute("DROP SCHEMA IF EXISTS auth CASCADE")
    await conn.close()


class User:
    def __init__(self, conn: asyncpg.Connection, name: str) -> None:
        self.conn = conn
        self.sub = str(uuid.uuid4())
        self.email = f"{name}@example.com"

    async def call(self, fn: str, *args: Any, role: str = "authenticated") -> Any:
        placeholders = ", ".join(f"${i + 1}" for i in range(len(args)))
        claims = json.dumps({"sub": self.sub, "email": self.email, "role": role})
        async with self.conn.transaction():
            await self.conn.execute(f"SET LOCAL ROLE {role}")
            await self.conn.execute("SELECT set_config('request.jwt.claims', $1, true)", claims)
            value = await self.conn.fetchval(f"SELECT public.{fn}({placeholders})::text", *args)
        return json.loads(value) if value else None  # void functions give ""

    async def push(self, *ops: dict[str, Any]) -> list[dict[str, Any]]:
        out = await self.call("sync_push", json.dumps(list(ops)))
        return list(out["results"])

    async def pull(self, cursor: int = 0, limit: int = 200) -> dict[str, Any]:
        return dict(await self.call("sync_pull", cursor, limit))


def op(entity: str, data: dict[str, Any] | None, **kw: Any) -> dict[str, Any]:
    entity_id = kw.pop("entity_id", None) or (data or {}).get("id") or str(uuid.uuid4())
    return {
        "op_id": kw.pop("op_id", None) or str(uuid.uuid4()),
        "entity": entity,
        "entity_id": entity_id,
        "kind": kw.pop("kind", "upsert"),
        "base_version": kw.pop("base_version", 0),
        "client_updated_at": kw.pop("at", "2026-08-15T10:00:00+00:00"),
        "data": data,
    }


def account(name: str = "HDFC", type_: str = "BANK", **kw: Any) -> dict[str, Any]:
    # Like the phone's payload: every local column, including ones the server owns.
    return {
        "id": str(uuid.uuid4()),
        "name": name,
        "type": type_,
        "opening_balance_paise": 0,
        "opening_balance_on": "2026-08-01",
        "is_archived": False,
        "sort_order": 0,
        "version": 99,
        "server_seq": 99,
        "created_at": "2020-01-01T00:00:00Z",
        **kw,
    }


def category(name: str = "Food", **kw: Any) -> dict[str, Any]:
    return {"id": str(uuid.uuid4()), "name": name, "kind": "EXPENSE", "is_active": True, **kw}


def expense(acct: str, cat: str, amount: int = 45_000, **kw: Any) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),
        "type": "EXPENSE",
        "status": "POSTED",
        "amount_paise": amount,
        "occurred_on": "2026-08-15",
        "description": "Lunch",
        "category_id": cat,
        "payment_method": "UPI",
        "from_account_id": acct,
        "source": "MANUAL",
        **kw,
    }


async def test_the_database_matches_the_server_migrations(db: asyncpg.Connection) -> None:
    from app.core.migrations import expected_head

    assert await db.fetchval("SELECT version_num FROM app.alembic_version") == expected_head()


async def test_me_creates_the_user_once(db: asyncpg.Connection) -> None:
    alice = User(db, "alice")
    first = await alice.call("sync_me")
    assert (first["email"], first["timezone"], first["base_currency"]) == (
        "alice@example.com",
        "Asia/Kolkata",
        "INR",
    )
    assert (await alice.call("sync_me"))["id"] == first["id"]
    assert await db.fetchval("SELECT count(*) FROM app.users") == 1


async def test_push_then_pull_round_trip(db: asyncpg.Connection) -> None:
    alice = User(db, "alice")
    a, c = account(), category()
    t = expense(a["id"], c["id"])
    ops = [op("account", a), op("category", c), op("transaction", t)]
    results = await alice.push(*ops)
    assert [(r["status"], r["version"], r["server_seq"]) for r in results] == [
        ("applied", 1, 1),
        ("applied", 1, 2),
        ("applied", 1, 3),
    ]
    # A replayed op answers "duplicate" with the stored result and changes nothing.
    replay = await alice.push(ops[0])
    assert (replay[0]["status"], replay[0]["server_seq"]) == ("duplicate", 1)

    pulled = await alice.pull()
    assert [(ch["entity"], ch["server_seq"]) for ch in pulled["changes"]] == [
        ("account", 1),
        ("category", 2),
        ("transaction", 3),
    ]
    assert (pulled["next_cursor"], pulled["has_more"]) == (3, False)
    record = pulled["changes"][2]["record"]
    assert "user_id" not in record and "import_batch_id" not in record
    assert (record["id"], record["amount_paise"], record["occurred_on"]) == (
        t["id"],
        45_000,
        "2026-08-15",
    )
    # Server-owned columns from the payload are ignored; defaults still apply.
    acct = pulled["changes"][0]["record"]
    assert (acct["version"], acct["server_seq"], acct["institution"]) == (1, 1, None)
    assert record["currency"] == "INR"

    paged = await alice.pull(0, 2)
    assert (len(paged["changes"]), paged["next_cursor"], paged["has_more"]) == (2, 2, True)
    assert (await alice.pull(2, 2))["changes"][0]["server_seq"] == 3


async def test_an_unchanged_upsert_keeps_its_version(db: asyncpg.Connection) -> None:
    alice = User(db, "alice")
    a = account()
    await alice.push(op("account", a))
    (again,) = await alice.push(op("account", a, base_version=1))
    assert (again["status"], again["version"], again["server_seq"]) == ("applied", 1, 1)
    (renamed,) = await alice.push(op("account", {**a, "name": "HDFC Savings"}, base_version=1))
    assert (renamed["version"], renamed["server_seq"]) == (2, 2)


async def test_duplicate_names_answer_with_the_existing_id(db: asyncpg.Connection) -> None:
    alice = User(db, "alice")
    food = category("Food")
    await alice.push(op("category", food))
    (clash,) = await alice.push(op("category", category("food")))
    assert clash["status"] == "rejected"
    assert clash["error"] == {
        "code": "DUPLICATE_NAME",
        "retryable": False,
        "detail": "Name already in use",
        "existing_id": food["id"],
    }
    # Payment defaults clash on the method the same way.
    a = account()
    await alice.push(op("account", a))
    first = {"id": str(uuid.uuid4()), "payment_method": "UPI", "account_id": a["id"]}
    await alice.push(op("payment_method_default", first))
    second = {"id": str(uuid.uuid4()), "payment_method": "UPI", "account_id": a["id"]}
    (res,) = await alice.push(op("payment_method_default", second))
    assert (res["error"]["code"], res["error"]["existing_id"]) == ("DUPLICATE_NAME", first["id"])
    (moved,) = await alice.push(
        op("payment_method_default", {**first, "payment_method": "CARD"}, base_version=1)
    )
    assert moved["error"]["code"] == "PAYMENT_DEFAULT_METHOD_IMMUTABLE"


async def test_a_missing_parent_is_retryable_and_not_remembered(db: asyncpg.Connection) -> None:
    alice = User(db, "alice")
    a, c = account(), category()
    t = op("transaction", expense(a["id"], c["id"]))
    (early,) = await alice.push(t)
    assert early["error"] == {
        "code": "SYNC_DEPENDENCY_MISSING",
        "retryable": True,
        "detail": "REFERENCE_NOT_FOUND",
    }
    await alice.push(op("account", a), op("category", c))
    (later,) = await alice.push(t)  # same op id: it was not stored as final
    assert later["status"] == "applied"


async def test_bad_values_are_rejected_without_breaking_the_batch(db: asyncpg.Connection) -> None:
    alice = User(db, "alice")
    good = account("Cash", "CASH")
    results = await alice.push(
        op("account", account("Wallet", "PIGGY_BANK")),
        op("account", {**account(), "name": None}),
        op("account", {**account("Card"), "opening_balance_on": "not-a-date"}),
        op("planet", {"id": str(uuid.uuid4())}),
        op("account", good),
    )
    assert [r["status"] for r in results] == ["rejected"] * 4 + ["applied"]
    assert results[0]["error"]["code"] == "CONSTRAINT_VIOLATION"
    assert results[0]["error"]["detail"] == "ck_accounts_type_valid"
    assert [r["error"]["code"] for r in results[1:4]] == ["VALIDATION_ERROR"] * 3
    assert await db.fetchval("SELECT count(*) FROM app.accounts") == 1


async def test_conflicts_are_last_writer_wins(db: asyncpg.Connection) -> None:
    alice = User(db, "alice")
    a = account()
    await alice.push(op("account", a, at="2026-08-15T10:00:00+00:00"))
    await alice.push(
        op("account", {**a, "name": "Server copy"}, base_version=1, at="2026-08-15T11:00:00+00:00")
    )

    # Another device edited version 1, but earlier: the server copy stays.
    (old,) = await alice.push(
        op("account", {**a, "name": "Old edit"}, base_version=1, at="2026-08-15T10:30:00+00:00")
    )
    assert (old["status"], old["winner"], old["record"]["name"]) == (
        "conflict_resolved",
        "server",
        "Server copy",
    )
    # A later edit on the same old version wins and returns the new copy.
    (new,) = await alice.push(
        op("account", {**a, "name": "New edit"}, base_version=1, at="2026-08-15T12:00:00+00:00")
    )
    assert (new["winner"], new["version"], new["record"]["name"]) == ("client", 3, "New edit")
    winners = await db.fetch("SELECT winner FROM app.sync_conflicts ORDER BY id")
    assert [w["winner"] for w in winners] == ["server", "client"]

    # A clock far in the future is capped at now + 2 minutes, so it can't win forever.
    (future,) = await alice.push(
        op("account", {**a, "name": "From 2099"}, base_version=3, at="2099-01-01T00:00:00+00:00")
    )
    assert future["status"] == "applied"
    stored = await db.fetchval(
        "SELECT client_updated_at < now() + interval '3 minutes' FROM app.accounts"
    )
    assert stored is True


async def test_deletes_are_tombstones(db: asyncpg.Connection) -> None:
    alice = User(db, "alice")
    a = account()
    await alice.push(op("account", a))
    (gone,) = await alice.push(
        op("account", None, entity_id=a["id"], kind="delete", base_version=1)
    )
    assert (gone["status"], gone["version"]) == ("applied", 2)
    tomb = (await alice.pull(1))["changes"][0]["record"]
    assert tomb["deleted_at"] is not None
    # Deleting a record the server never had (made and deleted offline) is fine.
    (ghost,) = await alice.push(op("account", None, kind="delete"))
    assert (ghost["status"], ghost["version"]) == ("applied", 0)
    # A tombstone no longer holds its name.
    (reuse,) = await alice.push(op("account", account(a["name"])))
    assert reuse["status"] == "applied"


async def test_users_never_see_or_touch_each_others_rows(db: asyncpg.Connection) -> None:
    alice, bob = User(db, "alice"), User(db, "bob")
    a = account()
    await alice.push(op("account", a))
    assert (await bob.pull())["changes"] == []
    (steal,) = await bob.push(op("account", {**a, "name": "Mine now"}))
    assert steal["error"]["code"] == "ID_IN_USE"
    assert (
        await db.fetchval("SELECT name FROM app.accounts WHERE id = $1", uuid.UUID(a["id"]))
        == "HDFC"
    )
    # The same names are fine for different users.
    (own,) = await bob.push(op("account", account()))
    assert own["status"] == "applied" and own["server_seq"] == 1


async def test_only_signed_in_callers_and_only_through_the_functions(
    db: asyncpg.Connection,
) -> None:
    alice = User(db, "alice")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await alice.call("sync_pull", 0, 10, role="anon")
    await alice.call("sync_me")
    async with db.transaction():
        await db.execute("SET LOCAL ROLE authenticated")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await db.fetch("SELECT * FROM app.accounts")
    # Signed in without a user id in the token: refused.
    nobody = User(db, "nobody")
    nobody.sub = ""
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await nobody.call("sync_me")


async def test_delete_my_account(db: asyncpg.Connection) -> None:
    alice, bob = User(db, "alice"), User(db, "bob")
    for user in (alice, bob):
        await db.execute(
            "INSERT INTO auth.users (id, email) VALUES ($1, $2)", uuid.UUID(user.sub), user.email
        )
        a, c = account(), category()
        await user.push(
            op("account", a), op("category", c), op("transaction", expense(a["id"], c["id"]))
        )
    await alice.call("delete_my_account")
    assert await db.fetchval("SELECT count(*) FROM app.users") == 1
    assert await db.fetchval("SELECT count(*) FROM app.transactions") == 1  # bob's
    assert (
        await db.fetchval("SELECT count(*) FROM auth.users WHERE id = $1", uuid.UUID(alice.sub))
        == 0
    )
    assert (await bob.pull())["next_cursor"] == 3
    await alice.call("delete_my_account")  # again: nothing left, no error


async def test_voice_quota(db: asyncpg.Connection) -> None:
    alice = User(db, "alice")
    first = await alice.call("voice_begin", "gpt-4o-mini", 42)
    assert (first["ok"], first["remaining"]) == (True, 49)
    await alice.call("voice_finish", first["log_id"], "ok", 900, 2, 210, 40)
    row = await db.fetchrow("SELECT * FROM app.voice_extraction_logs")
    assert row is not None
    assert (row["outcome"], row["input_chars"], row["proposals"], row["output_tokens"]) == (
        "ok",
        42,
        2,
        40,
    )
    # An outage doesn't use up the quota.
    down = await alice.call("voice_begin", "gpt-4o-mini", 10)
    await alice.call("voice_finish", down["log_id"], "unavailable", 15000, None, None, None)
    for _ in range(49):
        assert (await alice.call("voice_begin", "gpt-4o-mini", 10))["ok"] is True
    over = await alice.call("voice_begin", "gpt-4o-mini", 10)
    assert (over["ok"], over["code"], over["limit"]) == (False, "VOICE_QUOTA_EXCEEDED", 50)
    assert 0 < over["retry_after_seconds"] <= 86_400
    # Another user has their own quota.
    assert (await User(db, "bob").call("voice_begin", "m", 1))["ok"] is True
