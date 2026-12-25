import uuid
from collections.abc import Awaitable, Callable

import asyncpg
import pytest

from app import cli
from app.modules.categories.seed import DEFAULT_CATEGORIES

pytestmark = pytest.mark.integration

MakeUser = Callable[[str], Awaitable[uuid.UUID]]


@pytest.fixture
def cli_env(app_rw_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", app_rw_url)  # the CLI runs as the runtime role too


async def test_seed_creates_the_thirteen_categories(
    cli_env: None, make_user: MakeUser, admin_conn: asyncpg.Connection
) -> None:
    user = await make_user("seeded")
    assert await cli.seed_categories(user) == (13, 0)
    rows = await admin_conn.fetch(
        "SELECT name, kind, is_active, server_seq, version FROM app.categories ORDER BY sort_order"
    )
    assert [r["name"] for r in rows] == [c.name for c in DEFAULT_CATEGORIES]
    inactive = {r["name"] for r in rows if not r["is_active"]}
    assert inactive == {"Flat", "Home"}
    assert {r["name"] for r in rows if r["kind"] == "INVESTMENT"} == {"Investment"}
    assert sorted(r["server_seq"] for r in rows) == list(range(1, 14))  # visible to sync
    assert {r["version"] for r in rows} == {1}


async def test_seed_is_idempotent_and_keeps_user_edits(
    cli_env: None, make_user: MakeUser, admin_conn: asyncpg.Connection
) -> None:
    user = await make_user("seeded")
    await cli.seed_categories(user)
    await admin_conn.execute("UPDATE app.categories SET color = '#000000' WHERE name = 'Food'")
    assert await cli.seed_categories(user) == (0, 13)
    assert await admin_conn.fetchval("SELECT count(*) FROM app.categories") == 13
    assert (
        await admin_conn.fetchval("SELECT color FROM app.categories WHERE name = 'Food'")
        == "#000000"
    )


async def test_seed_skips_names_the_user_already_has_case_insensitively(
    cli_env: None, make_user: MakeUser, admin_conn: asyncpg.Connection
) -> None:
    user = await make_user("seeded")
    await admin_conn.execute(
        "INSERT INTO app.categories (id, user_id, server_seq, client_updated_at, name, kind)"
        " VALUES (gen_random_uuid(), $1, 1, now(), 'FOOD', 'EXPENSE')",
        user,
    )
    await admin_conn.execute("UPDATE app.user_sync_state SET last_seq = 1 WHERE user_id = $1", user)
    assert await cli.seed_categories(user) == (12, 1)


async def test_seed_only_touches_the_given_user(
    cli_env: None, make_user: MakeUser, admin_conn: asyncpg.Connection
) -> None:
    alice, bob = await make_user("alice"), await make_user("bob")
    await cli.seed_categories(alice)
    assert (
        await admin_conn.fetchval("SELECT count(*) FROM app.categories WHERE user_id = $1", bob)
        == 0
    )


def test_cli_argument_parsing() -> None:
    args = cli.build_parser().parse_args(
        ["seed-categories", "--user-id", "11111111-1111-1111-1111-111111111111"]
    )
    assert args.user_id == uuid.UUID("11111111-1111-1111-1111-111111111111")
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["seed-categories", "--user-id", "nope"])
