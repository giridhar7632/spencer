"""Task 10 demo: two devices talking to the sync API.

    cd backend && source .venv/bin/activate && python scripts/sync_demo.py

Self-contained: it starts a throwaway Postgres (pgserver, deleted afterwards), migrates it, and
runs the real app in-process with locally signed test tokens. Nothing touches Supabase.

It shows:
  1. phone A pushes a batch, then pushes the same batch again  -> every result is "duplicate"
  2. phone B pulls everything incrementally with cursors
  3. both phones edit the same expense offline               -> last writer wins, loser logged
  4. phone A pulls only what changed since its cursor
"""

import asyncio
import json
import os
import shutil
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pgserver
from sqlalchemy.engine import make_url

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import Settings
from app.core.ids import uuid7
from app.core.security import TokenVerifier
from app.main import create_app
from tests import db_helpers
from tests.jwt_factory import JwtFactory

API = "/api/v1/sync"


def at(minutes: float) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()


def op(entity: str, entity_id: str, data: dict[str, Any], base: int, when: str) -> dict[str, Any]:
    return {
        "op_id": str(uuid7()),
        "entity": entity,
        "entity_id": entity_id,
        "kind": "upsert",
        "base_version": base,
        "client_updated_at": when,
        "data": data,
    }


def show(title: str, payload: Any) -> None:
    print(f"\n== {title}")
    print(json.dumps(payload, indent=2, default=str))


async def run(
    client: httpx.AsyncClient, headers: dict[str, str], admin: asyncpg.Connection
) -> None:
    async def push(device: str, ops: list[dict[str, Any]]) -> list[dict[str, Any]]:
        r = await client.post(
            f"{API}/push", headers=headers, json={"device_id": device, "operations": ops}
        )
        r.raise_for_status()
        return list(r.json()["results"])

    async def pull(cursor: int, limit: int) -> dict[str, Any]:
        r = await client.get(
            f"{API}/pull", headers=headers, params={"cursor": cursor, "limit": limit}
        )
        r.raise_for_status()
        return dict(r.json())

    bank, food, lunch = str(uuid7()), str(uuid7()), str(uuid7())
    batch = [
        op("account", bank, {"name": "HDFC Savings", "type": "BANK"}, 0, at(-30)),
        op("category", food, {"name": "Food", "kind": "EXPENSE"}, 0, at(-30)),
        op(
            "transaction",
            lunch,
            {
                "type": "EXPENSE",
                "amount_paise": 45000,
                "occurred_on": datetime.now(UTC).date().isoformat(),
                "description": "Lunch",
                "category_id": food,
                "payment_method": "UPI",
                "from_account_id": bank,
            },
            0,
            at(-30),
        ),
    ]
    first = await push("phone-a", batch)
    show(
        "1a. phone A pushes 3 operations",
        [(r["status"], r.get("version"), r.get("server_seq")) for r in first],
    )
    again = await push("phone-a", batch)
    show(
        "1b. the same batch again (a retry after a lost response)",
        [(r["status"], r.get("version"), r.get("server_seq")) for r in again],
    )

    cursor, page = 0, 0
    print("\n== 2. phone B pulls everything, 2 changes per page")
    while True:
        body = await pull(cursor, 2)
        page += 1
        seqs = [(c["entity"], c["server_seq"]) for c in body["changes"]]
        more = body["has_more"]
        print(f"   page {page}: {seqs} -> next_cursor={body['next_cursor']} has_more={more}")
        cursor = body["next_cursor"]
        if not body["has_more"]:
            break
    phone_a_cursor = cursor

    expense = batch[2]["data"]
    a_edit = await push(
        "phone-a", [op("transaction", lunch, {**expense, "amount_paise": 48000}, 1, at(-10))]
    )
    b_edit = await push(
        "phone-b",
        [
            op(
                "transaction",
                lunch,
                {**expense, "amount_paise": 52000, "description": "Team lunch"},
                1,
                at(-5),
            )
        ],
    )
    show("3a. phone A edited the expense 10 minutes ago (base version 1)", a_edit)
    show(
        "3b. phone B edited the same version 5 minutes ago: a conflict, the later edit wins", b_edit
    )
    logged = await admin.fetch(
        "SELECT winner, base_version, server_version, losing_payload "
        "FROM app.sync_conflicts WHERE entity_id = $1",
        lunch,
    )
    show(
        "3c. the losing copy is kept in sync_conflicts",
        [dict(r) | {"losing_payload": json.loads(r["losing_payload"])} for r in logged],
    )

    body = await pull(phone_a_cursor, 50)
    show(
        f"4. phone A pulls from its cursor {phone_a_cursor}: only the changes it has not seen",
        [
            (c["entity"], c["server_seq"], c["record"]["amount_paise"], c["record"]["version"])
            for c in body["changes"]
        ],
    )


async def main() -> None:
    pgdata = Path(tempfile.mkdtemp(prefix="spencer-demo-", dir="/tmp"))
    server = pgserver.get_server(pgdata, cleanup_mode="delete")
    try:
        admin_url = server.get_uri().replace("postgresql://", "postgresql+asyncpg://", 1)
        os.environ["DATABASE_URL"] = admin_url
        await db_helpers.reset_schema(admin_url)
        await db_helpers.upgrade("head")
        admin = await asyncpg.connect(admin_url.replace("+asyncpg", ""))
        demo_password = "demo"  # a throwaway local database, deleted when the script ends
        await admin.execute(f"ALTER ROLE app_rw LOGIN PASSWORD '{demo_password}'")
        app_url = (
            make_url(admin_url)
            .set(username="app_rw", password=demo_password)
            .render_as_string(hide_password=False)
        )

        jwt = JwtFactory()
        # The issuer JwtFactory signs for.
        settings = Settings(
            environment="test", database_url=app_url, supabase_url="https://test.supabase.co"
        )
        app = create_app(settings, token_verifier=TokenVerifier(settings, fetcher=jwt.fetcher))
        headers = {"Authorization": f"Bearer {jwt.token('sub-demo', email='demo@example.com')}"}
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://demo") as client:
                await run(client, headers, admin)
        await admin.close()
    finally:
        server.cleanup()
        shutil.rmtree(pgdata, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
