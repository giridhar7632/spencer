"""The sync protocol end to end (plan section 8 and the sync row of section 20)."""

import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import asyncpg
import httpx
import pytest
from fastapi import FastAPI

from app.modules.recurring.schedule import occurrence_id
from app.worker import purge_processed_operations
from tests.helpers import new_id

pytestmark = pytest.mark.integration

PUSH = "/api/v1/sync/push"
PULL = "/api/v1/sync/pull"
Headers = Callable[[str], dict[str, str]]


def at(minutes: int = 0) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()


def op(
    entity: str,
    entity_id: str,
    data: dict[str, Any] | None = None,
    *,
    kind: str = "upsert",
    base: int = 0,
    when: str | None = None,
    op_id: str | None = None,
) -> dict[str, Any]:
    return {
        "op_id": op_id or new_id(),
        "entity": entity,
        "entity_id": entity_id,
        "kind": kind,
        "base_version": base,
        "client_updated_at": when or at(),
        "data": data if kind == "upsert" else None,
    }


def bank(name: str = "HDFC Savings") -> dict[str, Any]:
    # What the phone's outbox sends: the full record, with its own sync columns and timestamps.
    return {
        "name": name,
        "type": "BANK",
        "opening_balance_paise": 0,
        "is_archived": False,
        "sort_order": 0,
        "version": 0,
        "sync_status": "pending",
        "created_at": at(),
        "updated_at": at(),
        "deleted_at": None,
    }


def expense(account_id: str, category_id: str, amount: int = 45000, **kw: Any) -> dict[str, Any]:
    return {
        "type": "EXPENSE",
        "status": "POSTED",
        "amount_paise": amount,
        "currency": "INR",
        "occurred_on": "2026-08-17",
        "description": "Lunch",
        "category_id": category_id,
        "payment_method": "UPI",
        "from_account_id": account_id,
        "to_account_id": None,
        "source": "MANUAL",
        **kw,
    }


async def push(
    api: httpx.AsyncClient, headers: dict[str, str], *ops: dict[str, Any], device: str = "phone-a"
) -> list[dict[str, Any]]:
    r = await api.post(PUSH, headers=headers, json={"device_id": device, "operations": list(ops)})
    assert r.status_code == 200, r.text
    return list(r.json()["results"])


async def pull_all(
    api: httpx.AsyncClient, headers: dict[str, str], cursor: int = 0, limit: int = 200
) -> tuple[list[dict[str, Any]], int, int]:
    """Every change after `cursor`, page by page. Returns (changes, final cursor, pages)."""
    changes: list[dict[str, Any]] = []
    pages = 0
    while True:
        r = await api.get(PULL, headers=headers, params={"cursor": cursor, "limit": limit})
        assert r.status_code == 200, r.text
        body = r.json()
        pages += 1
        changes += body["changes"]
        cursor = body["next_cursor"]
        if not body["has_more"]:
            return changes, cursor, pages


async def setup(api: httpx.AsyncClient, headers: dict[str, str]) -> tuple[str, str]:
    account_id, category_id = new_id(), new_id()
    results = await push(
        api,
        headers,
        op("account", account_id, bank()),
        op("category", category_id, {"name": "Food", "kind": "EXPENSE", "is_active": True}),
    )
    assert [r["status"] for r in results] == ["applied", "applied"]
    return account_id, category_id


async def test_push_applies_and_pull_returns_changes_in_order(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    h = as_user("alice")
    account_id, category_id = await setup(api, h)
    tx_id = new_id()
    [result] = await push(api, h, op("transaction", tx_id, expense(account_id, category_id)))
    assert result["status"] == "applied" and result["version"] == 1

    changes, cursor, _ = await pull_all(api, h)
    assert [c["entity"] for c in changes] == ["account", "category", "transaction"]
    seqs = [c["server_seq"] for c in changes]
    assert seqs == sorted(seqs) and cursor == seqs[-1]
    record = changes[-1]["record"]
    assert record["id"] == tx_id and record["amount_paise"] == 45000 and record["version"] == 1
    assert "user_id" not in record and "import_batch_id" not in record

    nothing, same, _ = await pull_all(api, h, cursor)
    assert nothing == [] and same == cursor


async def test_pull_paginates_with_has_more(api: httpx.AsyncClient, as_user: Headers) -> None:
    h = as_user("alice")
    account_id, category_id = await setup(api, h)
    await push(
        api,
        h,
        *[op("transaction", new_id(), expense(account_id, category_id, 100 + i)) for i in range(5)],
    )
    r = await api.get(PULL, headers=h, params={"cursor": 0, "limit": 2})
    body = r.json()
    assert len(body["changes"]) == 2 and body["has_more"] is True
    changes, _, pages = await pull_all(api, h, limit=2)
    assert len(changes) == 7 and pages == 4
    assert len({c["record"]["id"] for c in changes}) == 7


async def test_replayed_batch_returns_duplicate_with_the_same_result(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    h = as_user("alice")
    account_id, category_id = await setup(api, h)
    batch = [op("transaction", new_id(), expense(account_id, category_id)) for _ in range(2)]
    first = await push(api, h, *batch)
    _, cursor, _ = await pull_all(api, h)
    second = await push(api, h, *batch)
    assert [r["status"] for r in second] == ["duplicate", "duplicate"]
    assert [(r["version"], r["server_seq"]) for r in second] == [
        (r["version"], r["server_seq"]) for r in first
    ]
    assert (await pull_all(api, h, cursor))[0] == []  # nothing written the second time


async def test_stale_version_last_writer_wins_both_ways(
    api: httpx.AsyncClient, as_user: Headers, admin_conn: asyncpg.Connection
) -> None:
    h = as_user("alice")
    account_id, category_id = await setup(api, h)
    tx_id = new_id()
    await push(api, h, op("transaction", tx_id, expense(account_id, category_id), when=at(-10)))
    # Device A edits at -5 (version 2).
    [a] = await push(
        api,
        h,
        op("transaction", tx_id, expense(account_id, category_id, 50000), base=1, when=at(-5)),
    )
    assert a["status"] == "applied" and a["version"] == 2

    # Device B edited the old version earlier (-8): the server's newer edit wins.
    [older] = await push(
        api,
        h,
        op("transaction", tx_id, expense(account_id, category_id, 60000), base=1, when=at(-8)),
        device="phone-b",
    )
    assert older["status"] == "conflict_resolved" and older["winner"] == "server"
    assert older["record"]["amount_paise"] == 50000 and older["version"] == 2

    # Device B edited later (-1): it wins, and the server's copy is logged as the loser.
    [newer] = await push(
        api,
        h,
        op("transaction", tx_id, expense(account_id, category_id, 70000), base=1, when=at(-1)),
        device="phone-b",
    )
    assert newer["status"] == "conflict_resolved" and newer["winner"] == "client"
    assert newer["record"]["amount_paise"] == 70000 and newer["version"] == 3

    logged = await admin_conn.fetch(
        "SELECT winner, base_version, server_version, losing_payload->>'amount_paise' AS amount "
        "FROM app.sync_conflicts WHERE entity_id = $1 ORDER BY id",
        tx_id,
    )
    assert [(r["winner"], r["base_version"], r["server_version"], r["amount"]) for r in logged] == [
        ("server", 1, 2, "60000"),
        ("client", 1, 2, "50000"),
    ]


async def test_a_future_clock_is_clamped(
    api: httpx.AsyncClient, as_user: Headers, admin_conn: asyncpg.Connection
) -> None:
    h = as_user("alice")
    account_id = new_id()
    await push(api, h, op("account", account_id, bank(), when=at(60 * 24 * 365)))
    stored = await admin_conn.fetchval(
        "SELECT client_updated_at FROM app.accounts WHERE id = $1", account_id
    )
    assert stored <= datetime.now(UTC) + timedelta(minutes=2, seconds=5)
    # So an honest later edit from another device still wins the conflict.
    [later] = await push(
        api, h, op("account", account_id, bank("Renamed"), base=0, when=at(3)), device="phone-b"
    )
    assert later["winner"] == "client" and later["record"]["name"] == "Renamed"


async def test_delete_then_update_restores_the_record(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    h = as_user("alice")
    account_id, category_id = await setup(api, h)
    tx_id = new_id()
    await push(api, h, op("transaction", tx_id, expense(account_id, category_id)))
    [deleted] = await push(api, h, op("transaction", tx_id, kind="delete", base=1))
    assert deleted["status"] == "applied" and deleted["version"] == 2
    changes, cursor, _ = await pull_all(api, h)
    assert changes[-1]["record"]["deleted_at"] is not None  # the tombstone is a normal change

    [again] = await push(api, h, op("transaction", tx_id, kind="delete", base=2))
    assert again["status"] == "applied" and again["version"] == 2  # already deleted: no new version
    [restored] = await push(
        api, h, op("transaction", tx_id, expense(account_id, category_id, 1200), base=2)
    )
    assert restored["status"] == "applied" and restored["version"] == 3
    [change] = (await pull_all(api, h, cursor))[0]
    assert change["record"]["deleted_at"] is None and change["record"]["amount_paise"] == 1200

    # Created and deleted offline: the server never saw it, so there is nothing to delete.
    [ghost] = await push(api, h, op("transaction", new_id(), kind="delete"))
    assert ghost == {"op_id": ghost["op_id"], "status": "applied", "version": 0}


async def test_missing_parent_is_retryable_and_not_remembered(
    api: httpx.AsyncClient, as_user: Headers, admin_conn: asyncpg.Connection
) -> None:
    h = as_user("alice")
    account_id, category_id = new_id(), new_id()
    child = op("transaction", new_id(), expense(account_id, category_id))
    [first] = await push(api, h, child)
    assert first["status"] == "rejected"
    assert (
        first["error"]["code"] == "SYNC_DEPENDENCY_MISSING" and first["error"]["retryable"] is True
    )
    assert (
        await admin_conn.fetchval(
            "SELECT count(*) FROM app.processed_operations WHERE op_id = $1", child["op_id"]
        )
        == 0
    )

    await push(
        api,
        h,
        op("account", account_id, bank()),
        op("category", category_id, {"name": "Food", "kind": "EXPENSE"}),
    )
    [retry] = await push(api, h, child)  # the same op, next cycle
    assert retry["status"] == "applied"


async def test_one_rejected_op_does_not_roll_back_the_batch(
    api: httpx.AsyncClient, as_user: Headers, admin_conn: asyncpg.Connection
) -> None:
    h = as_user("alice")
    account_id, category_id = await setup(api, h)
    good, bad, also_good = new_id(), new_id(), new_id()
    transfer_to_self = {
        "type": "TRANSFER",
        "amount_paise": 100,
        "occurred_on": "2026-08-17",
        "description": "Oops",
        "from_account_id": account_id,
        "to_account_id": account_id,
    }
    results = await push(
        api,
        h,
        op("transaction", good, expense(account_id, category_id)),
        op("transaction", bad, transfer_to_self),
        op("transaction", also_good, expense(account_id, category_id, 900)),
    )
    assert [r["status"] for r in results] == ["applied", "rejected", "applied"]
    assert results[1]["error"] == {
        "code": "LEDGER_INVALID_TRANSFER",
        "retryable": False,
        "detail": "from and to accounts must differ",
    }
    ids = {str(r["id"]) for r in await admin_conn.fetch("SELECT id FROM app.transactions")}
    assert {good, also_good} <= ids and bad not in ids
    # A final rejection is remembered: replaying it does not re-run the rules.
    [replay] = await push(
        api, h, op("transaction", bad, transfer_to_self, op_id=results[1]["op_id"])
    )
    assert replay["status"] == "duplicate" and replay["error"]["code"] == "LEDGER_INVALID_TRANSFER"


async def test_bad_payloads_are_rejected_not_errors(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    h = as_user("alice")
    account_id = new_id()
    results = await push(
        api,
        h,
        op("account", account_id, {"name": "", "type": "BANK"}),
        op("account", new_id(), {**bank(), "id": account_id}),
        op("account", new_id(), None),
    )
    assert [r["error"]["code"] for r in results] == ["VALIDATION_ERROR"] * 3
    assert all(r["error"]["retryable"] is False for r in results)


async def test_duplicate_name_returns_the_existing_id(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    h = as_user("alice")
    _, category_id = await setup(api, h)
    [dupe] = await push(
        api, h, op("category", new_id(), {"name": "food", "kind": "EXPENSE"}), device="reinstall"
    )
    assert dupe["status"] == "rejected"
    assert dupe["error"]["code"] == "DUPLICATE_NAME" and dupe["error"]["existing_id"] == category_id


async def test_payment_defaults_sync_by_id(api: httpx.AsyncClient, as_user: Headers) -> None:
    h = as_user("alice")
    account_id, _ = await setup(api, h)
    default_id = new_id()
    data = {"payment_method": "UPI", "account_id": account_id}
    [first] = await push(api, h, op("payment_method_default", default_id, data))
    assert first["status"] == "applied"
    # Another device chose its own id for UPI: it is told which id the server uses.
    [other] = await push(api, h, op("payment_method_default", new_id(), data), device="phone-b")
    assert (
        other["error"]["code"] == "DUPLICATE_NAME" and other["error"]["existing_id"] == default_id
    )
    [card] = await push(
        api,
        h,
        op(
            "payment_method_default", new_id(), {"payment_method": "CARD", "account_id": account_id}
        ),
    )
    assert card["error"]["code"] == "PAYMENT_DEFAULT_TYPE_MISMATCH"


async def test_service_rules_apply_to_deletes(api: httpx.AsyncClient, as_user: Headers) -> None:
    h = as_user("alice")
    account_id, category_id = await setup(api, h)
    await push(api, h, op("transaction", new_id(), expense(account_id, category_id)))
    [refused] = await push(api, h, op("category", category_id, kind="delete", base=1))
    assert refused["error"]["code"] == "CATEGORY_IN_USE"


async def test_rules_and_phone_made_occurrences_sync(
    api: httpx.AsyncClient, as_user: Headers, admin_conn: asyncpg.Connection
) -> None:
    """A phone offline creates a rule and its first occurrence (deterministic id, pending)."""
    h = as_user("alice")
    account_id, category_id = await setup(api, h)
    rule_id = new_id()
    rule = {
        "type": "EXPENSE",
        "amount_paise": 2_500_000,
        "description": "Home loan EMI",
        "category_id": category_id,
        "payment_method": "UPI",
        "from_account_id": account_id,
        "frequency": "MONTHLY",
        "day_of_month": 10,
        "start_on": "2026-08-01",
        "next_occurrence_on": "2026-09-10",
        "approval_mode": "REQUIRE_APPROVAL",
        "is_active": True,
        "sync_status": "pending",
    }
    occ_id = str(occurrence_id(uuid.UUID(rule_id), date(2026, 8, 10)))
    occurrence = expense(
        account_id,
        category_id,
        2_500_000,
        description="Home loan EMI",
        occurred_on="2026-08-10",
        status="PENDING_APPROVAL",
        source="RECURRING",
        recurring_transaction_id=rule_id,
        recurrence_occurrence_on="2026-08-10",
    )
    results = await push(
        api, h, op("recurring_transaction", rule_id, rule), op("transaction", occ_id, occurrence)
    )
    assert [r["status"] for r in results] == ["applied", "applied"]
    row = await admin_conn.fetchrow(
        "SELECT status, source, next_occurrence_on FROM app.transactions t "
        "JOIN app.recurring_transactions r ON r.id = t.recurring_transaction_id WHERE t.id = $1",
        occ_id,
    )
    assert (row["status"], row["source"], str(row["next_occurrence_on"])) == (
        "PENDING_APPROVAL",
        "RECURRING",
        "2026-09-10",
    )

    # Approving on the phone syncs the status.
    [approved] = await push(
        api, h, op("transaction", occ_id, {**occurrence, "status": "POSTED"}, base=1)
    )
    assert approved["status"] == "applied"
    assert (
        await admin_conn.fetchval("SELECT status FROM app.transactions WHERE id = $1", occ_id)
        == "POSTED"
    )

    # An occurrence id that isn't derived from (rule, date) is refused.
    [forged] = await push(api, h, op("transaction", new_id(), occurrence))
    assert forged["error"]["code"] == "OCCURRENCE_ID_MISMATCH"
    # An occurrence of a rule the server doesn't have yet waits for it.
    ghost_rule = new_id()
    ghost = {**occurrence, "recurring_transaction_id": ghost_rule}
    ghost_id = str(occurrence_id(uuid.UUID(ghost_rule), date(2026, 8, 10)))
    [waiting] = await push(api, h, op("transaction", ghost_id, ghost))
    assert waiting["error"]["code"] == "SYNC_DEPENDENCY_MISSING"


async def test_another_users_id_is_refused_and_invisible(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    alice, bob = as_user("alice"), as_user("bob")
    account_id, _ = await setup(api, alice)
    [hijack] = await push(api, bob, op("account", account_id, bank("Mine now"), base=1))
    assert hijack["status"] == "rejected" and hijack["error"]["code"] == "ID_IN_USE"
    changes, _, _ = await pull_all(api, bob)
    assert changes == []


async def test_concurrent_pushes_never_let_a_pull_skip_a_change(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    """Two devices push at once while a third keeps pulling. Every row must reach the puller,
    and the sequence numbers must have no gaps: seq order is commit order."""
    h = as_user("alice")
    account_id, category_id = await setup(api, h)
    _, start, _ = await pull_all(api, h)

    def batch() -> list[dict[str, Any]]:
        return [
            op("transaction", new_id(), expense(account_id, category_id, 100 + i))
            for i in range(15)
        ]

    seen: dict[str, int] = {}
    done = asyncio.Event()

    async def puller() -> None:
        cursor = start
        while True:
            finished = done.is_set()
            changes, cursor, _ = await pull_all(api, h, cursor, limit=7)
            for c in changes:
                seen[c["record"]["id"]] = c["server_seq"]
            if finished:
                return
            await asyncio.sleep(0)

    async def pushes() -> list[list[dict[str, Any]]]:
        try:
            return list(
                await asyncio.gather(*(push(api, h, *batch(), device=f"d{i}") for i in range(4)))
            )
        finally:
            done.set()

    results, _ = await asyncio.gather(pushes(), puller())
    pushed = {r["op_id"] for rs in results for r in rs}
    assert len(pushed) == 60 and all(r["status"] == "applied" for rs in results for r in rs)
    assert len(seen) == 60
    seqs = sorted(seen.values())
    assert seqs == list(range(start + 1, start + 61))


async def test_worker_purges_old_replay_records(
    api: httpx.AsyncClient, as_user: Headers, admin_conn: asyncpg.Connection, api_app: FastAPI
) -> None:
    h = as_user("alice")
    account_id, category_id = await setup(api, h)
    [old] = await push(api, h, op("transaction", new_id(), expense(account_id, category_id)))
    await admin_conn.execute(
        "UPDATE app.processed_operations SET created_at = now() - interval '31 days' "
        "WHERE op_id = $1",
        old["op_id"],
    )
    removed = await purge_processed_operations(api_app.state.engine)
    assert removed == 1
    assert (
        await admin_conn.fetchval("SELECT count(*) FROM app.processed_operations") == 2
    )  # setup's two ops
