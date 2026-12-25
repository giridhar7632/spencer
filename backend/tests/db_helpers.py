"""Helpers to run Alembic and reset the schema in integration tests."""

import asyncio
from pathlib import Path

import asyncpg
from alembic.config import Config

from alembic import command

BACKEND_DIR = Path(__file__).resolve().parents[1]


def alembic_config() -> Config:
    return Config(str(BACKEND_DIR / "alembic.ini"))


async def run_alembic(fn: object, *args: object) -> None:
    """Alembic's async env.py calls asyncio.run, so it must run in a worker thread."""
    await asyncio.to_thread(fn, alembic_config(), *args)  # type: ignore[operator]


async def upgrade(revision: str = "head") -> None:
    await run_alembic(command.upgrade, revision)


async def downgrade(revision: str) -> None:
    await run_alembic(command.downgrade, revision)


async def check() -> None:
    await run_alembic(command.check)


async def reset_schema(database_url: str) -> None:
    conn = await asyncpg.connect(database_url.replace("+asyncpg", ""))
    try:
        await conn.execute("DROP SCHEMA IF EXISTS app CASCADE")
    finally:
        await conn.close()
