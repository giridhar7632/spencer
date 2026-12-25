"""Constraint names are part of the API contract: error translation and tests match on them."""

import asyncpg
import pytest

pytestmark = pytest.mark.integration


async def test_check_constraints_are_named_once(
    admin_conn: asyncpg.Connection,
) -> None:
    rows = await admin_conn.fetch(
        "SELECT conname, conrelid::regclass::text AS tbl FROM pg_constraint "
        "WHERE contype = 'c' AND connamespace = 'app'::regnamespace"
    )
    assert rows, "expected CHECK constraints in the app schema"
    for row in rows:
        table = row["tbl"].removeprefix("app.")
        assert row["conname"].startswith(f"ck_{table}_"), row["conname"]
        assert not row["conname"].startswith(f"ck_{table}_ck_"), row["conname"]
