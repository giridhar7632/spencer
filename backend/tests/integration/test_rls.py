"""Row-level security, exercised as the real runtime role (superusers would bypass it)."""

import uuid
from collections.abc import AsyncIterator

import asyncpg
import pytest

pytestmark = pytest.mark.integration

A = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
B = uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")


@pytest.fixture
async def two_users(admin_conn: asyncpg.Connection) -> None:
    await admin_conn.execute(
        "INSERT INTO app.users (id, auth_subject) VALUES ($1, 'sub-a'), ($2, 'sub-b')", A, B
    )
    await admin_conn.execute("INSERT INTO app.user_sync_state (user_id) VALUES ($1), ($2)", A, B)


@pytest.fixture
async def rw(app_rw_url: str, two_users: None) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(app_rw_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def _as_user(conn: asyncpg.Connection, user_id: uuid.UUID) -> None:
    await conn.execute("SELECT set_config('app.user_id', $1, true)", str(user_id))


async def test_no_context_means_no_rows(rw: asyncpg.Connection) -> None:
    assert await rw.fetchval("SELECT count(*) FROM app.users") == 0
    assert await rw.fetchval("SELECT count(*) FROM app.user_sync_state") == 0


async def test_user_context_shows_only_own_rows(rw: asyncpg.Connection) -> None:
    async with rw.transaction():
        await _as_user(rw, A)
        assert [
            r["auth_subject"] for r in await rw.fetch("SELECT auth_subject FROM app.users")
        ] == ["sub-a"]
        assert await rw.fetchval("SELECT count(*) FROM app.user_sync_state") == 1


async def test_auth_subject_context_resolves_only_that_subject(rw: asyncpg.Connection) -> None:
    async with rw.transaction():
        await rw.execute("SELECT set_config('app.auth_subject', 'sub-b', true)")
        rows = await rw.fetch("SELECT id FROM app.users")
    assert [r["id"] for r in rows] == [B]


async def test_context_is_transaction_local(rw: asyncpg.Connection) -> None:
    async with rw.transaction():
        await _as_user(rw, A)
        assert await rw.fetchval("SELECT count(*) FROM app.users") == 1
    assert await rw.fetchval("SELECT count(*) FROM app.users") == 0  # next txn on same connection


async def test_cannot_update_another_users_row(
    rw: asyncpg.Connection, admin_conn: asyncpg.Connection
) -> None:
    async with rw.transaction():
        await _as_user(rw, A)
        result = await rw.execute("UPDATE app.users SET display_name = 'hacked' WHERE id = $1", B)
    assert result == "UPDATE 0"
    assert await admin_conn.fetchval("SELECT display_name FROM app.users WHERE id = $1", B) is None


async def test_cannot_hand_a_row_to_another_user(rw: asyncpg.Connection) -> None:
    async with rw.transaction():
        await _as_user(rw, A)
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await rw.execute("UPDATE app.users SET id = $1 WHERE id = $2", B, A)


async def test_cannot_insert_a_user_for_a_different_subject(rw: asyncpg.Connection) -> None:
    async with rw.transaction():
        await rw.execute("SELECT set_config('app.auth_subject', 'sub-c', true)")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await rw.execute("INSERT INTO app.users (auth_subject) VALUES ('someone-else')")


async def test_can_insert_own_subject(rw: asyncpg.Connection) -> None:
    async with rw.transaction():
        await rw.execute("SELECT set_config('app.auth_subject', 'sub-c', true)")
        await rw.execute("INSERT INTO app.users (auth_subject) VALUES ('sub-c')")


async def test_users_cannot_be_deleted_by_the_runtime_role(
    rw: asyncpg.Connection, admin_conn: asyncpg.Connection
) -> None:
    async with rw.transaction():
        await _as_user(rw, A)
        result = await rw.execute("DELETE FROM app.users WHERE id = $1", A)
    assert result == "DELETE 0"
    assert await admin_conn.fetchval("SELECT count(*) FROM app.users") == 2


async def test_sync_state_is_isolated(rw: asyncpg.Connection) -> None:
    async with rw.transaction():
        await _as_user(rw, A)
        assert (
            await rw.fetchval("SELECT count(*) FROM app.user_sync_state WHERE user_id = $1", B) == 0
        )
        assert (
            await rw.execute("UPDATE app.user_sync_state SET last_seq = 99 WHERE user_id = $1", B)
            == "UPDATE 0"
        )
        assert (
            await rw.execute("UPDATE app.user_sync_state SET last_seq = 5 WHERE user_id = $1", A)
            == "UPDATE 1"
        )


async def test_cannot_create_sync_state_for_someone_else(
    rw: asyncpg.Connection, admin_conn: asyncpg.Connection
) -> None:
    await admin_conn.execute("DELETE FROM app.user_sync_state WHERE user_id = $1", B)
    async with rw.transaction():
        await _as_user(rw, A)
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await rw.execute("INSERT INTO app.user_sync_state (user_id) VALUES ($1)", B)


async def test_runtime_role_cannot_run_ddl(rw: asyncpg.Connection) -> None:
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await rw.execute("CREATE TABLE app.sneaky (id int)")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await rw.execute("ALTER TABLE app.users DISABLE ROW LEVEL SECURITY")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await rw.execute("DROP TABLE app.users")


async def test_runtime_role_can_read_but_not_write_the_revision_table(
    rw: asyncpg.Connection,
) -> None:
    assert await rw.fetchval("SELECT count(*) FROM app.alembic_version") == 1
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await rw.execute("UPDATE app.alembic_version SET version_num = 'x'")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await rw.execute("DELETE FROM app.alembic_version")


async def test_check_constraints_apply(rw: asyncpg.Connection) -> None:
    async with rw.transaction():
        await _as_user(rw, A)
        with pytest.raises(asyncpg.CheckViolationError):
            await rw.execute("UPDATE app.users SET base_currency = 'inr' WHERE id = $1", A)
    async with rw.transaction():
        await _as_user(rw, A)
        with pytest.raises(asyncpg.CheckViolationError):
            await rw.execute("UPDATE app.users SET display_name = '' WHERE id = $1", A)
