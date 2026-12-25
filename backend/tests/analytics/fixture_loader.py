"""Loads a shared analytics fixture into Postgres for one user.

Rows are inserted directly (not through the API) because fixtures need states the API cannot
create: imported rows, pending approvals, skipped occurrences. The CHECK constraints still apply.
"""

import json
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import asyncpg

FIXTURE_DIR = Path(__file__).resolve().parents[3] / "shared" / "fixtures" / "analytics"


def fixture_paths() -> list[Path]:
    return sorted(FIXTURE_DIR.glob("*.json"))


def load(path: Path) -> dict[str, Any]:
    return dict(json.loads(path.read_text()))


async def seed(
    conn: asyncpg.Connection, user_id: uuid.UUID, fixture: dict[str, Any]
) -> dict[str, uuid.UUID]:
    """Insert the fixture's accounts, categories and transactions. Returns key -> id."""
    ids: dict[str, uuid.UUID] = {}
    seq = 0

    def next_seq() -> int:
        nonlocal seq
        seq += 1
        return seq

    for a in fixture["accounts"]:
        ids[a["key"]] = uuid.uuid4()
        opening_on = a.get("opening_balance_on")
        await conn.execute(
            "INSERT INTO app.accounts (id, user_id, server_seq, client_updated_at, name, type,"
            " opening_balance_paise, opening_balance_on)"
            " VALUES ($1, $2, $3, now(), $4, $5, $6, $7)",
            ids[a["key"]],
            user_id,
            next_seq(),
            a.get("name", a["key"]),
            a["type"],
            a.get("opening_balance_paise", 0),
            date.fromisoformat(opening_on) if opening_on else None,
        )
    for c in fixture["categories"]:
        ids[c["key"]] = uuid.uuid4()
        await conn.execute(
            "INSERT INTO app.categories (id, user_id, server_seq, client_updated_at, name, kind)"
            " VALUES ($1, $2, $3, now(), $4, $5)",
            ids[c["key"]],
            user_id,
            next_seq(),
            c["name"],
            c["kind"],
        )

    def ref(key: str | None) -> uuid.UUID | None:
        return ids[key] if key else None

    for t in fixture["transactions"]:
        tx_id = uuid.uuid4()
        if "key" in t:
            ids[t["key"]] = tx_id
        await conn.execute(
            "INSERT INTO app.transactions (id, user_id, server_seq, client_updated_at, type,"
            " status, amount_paise, occurred_on, description, category_id, payment_method,"
            " from_account_id, to_account_id, refund_of_transaction_id, source, deleted_at)"
            " VALUES ($1, $2, $3, now(), $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)",
            tx_id,
            user_id,
            next_seq(),
            t["type"],
            t.get("status", "POSTED"),
            t["amount_paise"],
            date.fromisoformat(t["occurred_on"]),
            t.get("description", t["type"].lower()),
            ref(t.get("category")),
            t.get("payment_method"),
            ref(t.get("from")),
            ref(t.get("to")),
            ref(t.get("refund_of")),
            t.get("source", "MANUAL"),
            datetime.now(UTC) if t.get("deleted") else None,
        )
    await conn.execute(
        "UPDATE app.user_sync_state SET last_seq = $2 WHERE user_id = $1", user_id, seq
    )
    return ids
