"""The whole import journey on the user's real 19-row Notion sample."""

import uuid
from datetime import UTC, datetime

import asyncpg
import pytest

from tests.imports.helpers import SAMPLE, committed, confirm, post, upload, validated
from tests.ledger_setup import API, Ledger

pytestmark = pytest.mark.integration


async def test_upload_suggests_mapping_and_options(ledger: Ledger) -> None:
    r = await upload(ledger, SAMPLE.read_bytes(), name="../../Expenses 2025.csv")
    assert r.status_code == 201, r.text
    batch = r.json()
    assert (batch["status"], batch["row_count"], batch["filename"]) == (
        "UPLOADED",
        19,
        "Expenses 2025.csv",
    )
    assert batch["headers"][:4] == ["Date", "Name", "Category", "Amount"]
    assert batch["column_mapping"]["created_at"] == "Created"
    assert "Receipt" not in batch["column_mapping"].values()
    assert batch["options"]["payment_accounts"] == {
        "UPI": ledger.bank,
        "CARD": ledger.card,
        "CASH": ledger.cash,
    }
    assert batch["options"]["investment"]["account_id"] == ledger.investments
    assert batch["options"]["inactive_categories"] == ["Flat", "Home"]
    assert batch["sample"][0]["Name"] == "chicken"
    assert batch["preview"] is None


async def test_preview_before_anything_is_written(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    batch = await validated(ledger, SAMPLE.read_bytes())
    p = batch["preview"]
    assert batch["status"] == "VALIDATED"
    assert p["status_counts"] == {
        "VALID": 19,
        "POSSIBLE_DUPLICATE": 0,
        "LIKELY_DUPLICATE": 0,
        "INVALID": 0,
    }
    assert p["included"] == {"count": 19, "total_paise": 2_825_100}  # ₹28,251.00
    assert p["raw"]["total_paise"] == 2_825_100
    assert p["balance"]["balanced"] is True
    # Food, Shopping and Transport already exist; the rest are created at commit.
    assert sorted((c["name"], c["is_active"]) for c in p["categories_to_create"]) == [
        ("Bills & Utilities", True),
        ("Home", False),
        ("Travel", True),
    ]
    assert p["trips_to_create"] == ["Mysore"]
    assert p["inactive_category_usage"] == [
        {"category": "Home", "count": 1, "first_date": "2025-08-12", "last_date": "2025-08-12"}
    ]
    methods = {m["payment_method"]: m["count"] for m in p["by_payment_method"]}
    assert methods == {"UPI": 8, "CASH": 7, "CARD": 4}
    assert await admin_conn.fetchval("SELECT count(*) FROM app.transactions") == 0


async def test_commit_writes_the_history_and_reconciles(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    batch = await committed(ledger, SAMPLE.read_bytes())
    s = batch["summary"]
    assert batch["status"] == "COMMITTED"
    assert (s["imported"], s["skipped"], s["invalid"], s["total_paise"]) == (19, 0, 0, 2_825_100)
    assert s["reconciliation"]["matches"] is True
    assert s["reconciliation"]["ledger"] == {"count": 19, "total_paise": 2_825_100}
    assert s["reconciliation"]["file"]["balanced"] is True
    assert {c["category"]: c["count"] for c in s["by_category"]}["Bills & Utilities"] == 9

    rows = await admin_conn.fetch(
        "SELECT t.*, c.name AS category, c.is_active, tr.name AS trip FROM app.transactions t"
        " LEFT JOIN app.categories c ON c.id = t.category_id"
        " LEFT JOIN app.trips tr ON tr.id = t.trip_id ORDER BY t.import_row_number"
    )
    assert len(rows) == 19
    assert {r["source"] for r in rows} == {"NOTION_IMPORT"}
    assert {r["type"] for r in rows} == {"EXPENSE"}
    assert len({r["server_seq"] for r in rows}) == 19  # each is a separate change for sync
    chicken, consultation, tickets, home = rows[0], rows[2], rows[4], rows[9]
    assert (chicken["from_account_id"], chicken["payment_method"]) == (
        uuid.UUID(ledger.bank),
        "UPI",
    )
    assert chicken["created_at"] == datetime(2025, 8, 17, 6, 3, tzinfo=UTC)  # 11:33 AM IST
    assert consultation["notes"] == "consultation 410 + medicines 1105"
    assert consultation["from_account_id"] == uuid.UUID(ledger.cash)
    assert (tickets["amount_paise"], tickets["trip"]) == (973_900, "Mysore")
    assert (home["category"], home["is_active"]) == ("Home", False)

    r = await ledger.api.get(
        f"{API}/analytics/summary", headers=ledger.headers, params={"month": "2025-08"}
    )
    assert r.json()["expenses_paise"] == 2_825_100


async def test_same_file_cannot_be_imported_twice(ledger: Ledger) -> None:
    first = await committed(ledger, SAMPLE.read_bytes())
    again = await upload(ledger, SAMPLE.read_bytes())
    assert again.status_code == 409
    assert (again.json()["code"], again.json()["existing_batch_id"]) == (
        "IMPORT_ALREADY_COMMITTED",
        first["id"],
    )


async def test_rollback_removes_everything_the_import_added(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    batch = await committed(ledger, SAMPLE.read_bytes())
    r = await post(ledger, batch["id"], "rollback")
    assert r.status_code == 200, r.text
    rolled = r.json()
    assert rolled["status"] == "ROLLED_BACK"
    assert rolled["summary"]["rolled_back"]["transactions"] == 19
    assert len(rolled["summary"]["rolled_back"]["categories_removed"]) == 3
    assert len(rolled["summary"]["rolled_back"]["trips_removed"]) == 1
    live = await admin_conn.fetchval(
        "SELECT count(*) FROM app.transactions WHERE deleted_at IS NULL"
    )
    assert live == 0
    # Tombstones carry fresh sequence numbers, so the phone learns about the deletions.
    seqs = await admin_conn.fetch("SELECT server_seq, version FROM app.transactions")
    assert len({r["server_seq"] for r in seqs}) == 19 and {r["version"] for r in seqs} == {2}
    names = {
        r["name"]
        for r in await admin_conn.fetch("SELECT name FROM app.categories WHERE deleted_at IS NULL")
    }
    assert names == {"Food", "Transport", "Shopping", "Investment"}  # pre-existing ones stay
    summary = await ledger.api.get(
        f"{API}/analytics/summary", headers=ledger.headers, params={"month": "2025-08"}
    )
    assert summary.json()["expenses_paise"] == 0
    # After a rollback the same file may be imported again.
    assert (await upload(ledger, SAMPLE.read_bytes())).status_code == 201
    assert (await post(ledger, batch["id"], "rollback")).status_code == 409


async def test_rollback_keeps_categories_the_user_started_using(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    batch = await committed(ledger, SAMPLE.read_bytes())
    travel = await admin_conn.fetchval("SELECT id FROM app.categories WHERE name = 'Travel'")
    await ledger.expense(10_000, category_id=str(travel), occurred_on="2026-08-01")
    r = await post(ledger, batch["id"], "rollback")
    assert len(r.json()["summary"]["rolled_back"]["categories_removed"]) == 2
    alive = await admin_conn.fetchval(
        "SELECT deleted_at IS NULL FROM app.categories WHERE id = $1", travel
    )
    assert alive is True


async def test_rollback_is_blocked_by_later_refunds(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    batch = await committed(ledger, SAMPLE.read_bytes())
    meesho = await admin_conn.fetchval("SELECT id FROM app.transactions WHERE description='meesho'")
    r = await ledger.api.put(
        f"{API}/transactions/{meesho}/refunds/{uuid.uuid4()}",
        headers=ledger.headers,
        json={"amount_paise": 9_000, "occurred_on": "2025-08-20"},
    )
    assert r.status_code == 201, r.text
    blocked = await post(ledger, batch["id"], "rollback")
    assert (blocked.status_code, blocked.json()["code"]) == (409, "IMPORT_HAS_DEPENDENTS")


async def test_imported_rows_stay_editable(ledger: Ledger, admin_conn: asyncpg.Connection) -> None:
    await committed(ledger, SAMPLE.read_bytes())
    petrol = await admin_conn.fetchval("SELECT id FROM app.transactions WHERE description='petrol'")
    r = await ledger.api.patch(
        f"{API}/transactions/{petrol}",
        headers=ledger.headers,
        json={"category_id": ledger.transport},
    )
    assert r.status_code == 200, r.text
    assert (r.json()["source"], r.json()["category_id"]) == ("NOTION_IMPORT", ledger.transport)


async def test_state_machine_is_enforced(ledger: Ledger) -> None:
    batch = (await upload(ledger, SAMPLE.read_bytes())).json()
    for action in ("validate", "commit", "rollback"):
        r = await post(ledger, batch["id"], action)
        assert (r.status_code, r.json()["code"]) == (409, "IMPORT_INVALID_STATE"), action
    patch = await ledger.api.patch(
        f"{API}/imports/{batch['id']}/rows/1", headers=ledger.headers, json={"included": False}
    )
    assert patch.status_code == 409
    export = await ledger.api.get(f"{API}/imports/{batch['id']}/export", headers=ledger.headers)
    assert export.status_code == 409
    await confirm(ledger, batch)
    assert (await post(ledger, batch["id"], "commit")).status_code == 409  # not validated yet
    assert (await post(ledger, batch["id"], "validate")).status_code == 200
    assert (await post(ledger, batch["id"], "commit")).status_code == 200
    assert (await post(ledger, batch["id"], "commit")).status_code == 409
    assert (await confirm(ledger, batch)).status_code == 409  # committed batches are final


async def test_changing_the_mapping_discards_the_validation(ledger: Ledger) -> None:
    batch = await validated(ledger, SAMPLE.read_bytes())
    r = await confirm(ledger, batch, timezone="UTC")
    assert (r.json()["status"], r.json()["preview"]) == ("MAPPED", None)
    rows = await ledger.api.get(f"{API}/imports/{batch['id']}/rows", headers=ledger.headers)
    assert {row["status"] for row in rows.json()["items"]} == {"PENDING"}


async def test_list_get_and_rows(ledger: Ledger) -> None:
    batch = await validated(ledger, SAMPLE.read_bytes())
    listing = (await ledger.api.get(f"{API}/imports", headers=ledger.headers)).json()["items"]
    assert [(b["id"], b["status"], b["row_count"]) for b in listing] == [
        (batch["id"], "VALIDATED", 19)
    ]
    one = await ledger.api.get(f"{API}/imports/{batch['id']}", headers=ledger.headers)
    assert one.json()["preview"]["included"]["count"] == 19
    page = await ledger.api.get(
        f"{API}/imports/{batch['id']}/rows", headers=ledger.headers, params={"limit": 7}
    )
    body = page.json()
    assert [r["row_number"] for r in body["items"]] == list(range(1, 8))
    assert body["next_after"] == 7
    first = body["items"][0]
    assert first["raw"]["Name"] == "chicken"
    assert first["parsed"]["amount_paise"] == 40_000
    rest = await ledger.api.get(
        f"{API}/imports/{batch['id']}/rows",
        headers=ledger.headers,
        params={"after": 7, "limit": 100},
    )
    assert len(rest.json()["items"]) == 12 and rest.json()["next_after"] is None
