"""Helpers to compare the database's Alembic revision with the code's head."""

from functools import lru_cache
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import DB_SCHEMA

ALEMBIC_DIR = Path(__file__).resolve().parents[2] / "alembic"


@lru_cache
def expected_head() -> str | None:
    config = Config()
    config.set_main_option("script_location", str(ALEMBIC_DIR))
    return ScriptDirectory.from_config(config).get_current_head()


async def current_revision(session: AsyncSession) -> str | None:
    try:
        # DB_SCHEMA is a module constant, not user input.
        query = text(f"SELECT version_num FROM {DB_SCHEMA}.alembic_version")  # noqa: S608
        result = await session.execute(query)
    except (ProgrammingError, DBAPIError):
        await session.rollback()
        return None
    return result.scalar_one_or_none()
