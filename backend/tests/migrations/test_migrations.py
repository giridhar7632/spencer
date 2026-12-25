import asyncpg
import pytest

from tests import db_helpers

pytestmark = pytest.mark.integration


async def _fetch(database_url: str, sql: str) -> list[asyncpg.Record]:
    conn = await asyncpg.connect(database_url.replace("+asyncpg", ""))
    try:
        return await conn.fetch(sql)
    finally:
        await conn.close()


async def test_upgrade_head_on_empty_database(database_url: str, unmigrated_db: None) -> None:
    await db_helpers.upgrade("head")
    schemas = await _fetch(
        database_url, "SELECT schema_name FROM information_schema.schemata WHERE schema_name='app'"
    )
    assert len(schemas) == 1
    version = await _fetch(database_url, "SELECT version_num FROM app.alembic_version")
    assert [r["version_num"] for r in version] == ["0001"]


async def test_upgrade_is_idempotent(database_url: str, migrated_db: None) -> None:
    await db_helpers.upgrade("head")  # second run is a no-op
    version = await _fetch(database_url, "SELECT version_num FROM app.alembic_version")
    assert len(version) == 1


async def test_downgrade_then_upgrade_round_trip(database_url: str, migrated_db: None) -> None:
    await db_helpers.downgrade("base")
    assert await _fetch(database_url, "SELECT version_num FROM app.alembic_version") == []
    await db_helpers.upgrade("head")
    version = await _fetch(database_url, "SELECT version_num FROM app.alembic_version")
    assert [r["version_num"] for r in version] == ["0001"]


async def test_models_and_migrations_have_no_drift(migrated_db: None) -> None:
    await db_helpers.check()  # raises if autogenerate would produce changes
