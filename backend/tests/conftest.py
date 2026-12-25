import os
import shutil
import tempfile
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import asyncpg
import httpx
import pytest
from fastapi import FastAPI

from app.core.config import Settings, get_settings
from app.main import create_app
from tests import db_helpers

DEFAULT_TEST_DB = "postgresql+asyncpg://spencer:spencer@localhost:5432/spencer"
# A port nothing listens on, for "database down" scenarios.
UNREACHABLE_DB = "postgresql+asyncpg://spencer:spencer@127.0.0.1:1/spencer"


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> None:
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def embedded_postgres_url() -> Iterator[str | None]:
    """Throwaway Postgres 16 from the `pgserver` dev dependency (no Docker, no system install).

    Used only when TEST_DATABASE_URL is not set. CI sets it and uses a service container.
    The data directory lives in /tmp and is deleted when the session ends. It is never
    pointed at Supabase or any other real database.
    """
    if os.environ.get("TEST_DATABASE_URL"):
        yield None
        return
    try:
        import pgserver
    except ImportError:
        yield None
        return
    # Unix sockets have a ~104 char path limit on macOS, so keep the path short.
    pgdata = Path(tempfile.mkdtemp(prefix="spencer-pg-", dir="/tmp"))
    server = pgserver.get_server(pgdata, cleanup_mode="delete")
    try:
        yield server.get_uri().replace("postgresql://", "postgresql+asyncpg://", 1)
    finally:
        server.cleanup()
        shutil.rmtree(pgdata, ignore_errors=True)


@pytest.fixture(scope="session")
async def database_url(embedded_postgres_url: str | None) -> str:
    """URL of a reachable Postgres. Skips locally if none; fails in CI (REQUIRE_DB=1)."""
    url = os.environ.get("TEST_DATABASE_URL") or embedded_postgres_url or DEFAULT_TEST_DB
    try:
        conn = await asyncpg.connect(url.replace("+asyncpg", ""), timeout=3)
    except (OSError, asyncpg.PostgresError, TimeoutError) as exc:
        message = f"Postgres not reachable at the test URL ({type(exc).__name__})"
        if os.environ.get("REQUIRE_DB") == "1":
            pytest.fail(message)
        pytest.skip(message)
    await conn.close()
    return url


def make_settings(**overrides: object) -> Settings:
    base: dict[str, object] = {"environment": "test", "database_url": UNREACHABLE_DB}
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def client_for(app: FastAPI) -> httpx.AsyncClient:
    """Client that runs against the app in-process. Unhandled errors become 500 responses."""
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


@pytest.fixture
async def unmigrated_db(database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Postgres with the `app` schema dropped (nothing migrated)."""
    monkeypatch.setenv("DATABASE_URL", database_url)
    await db_helpers.reset_schema(database_url)


@pytest.fixture
async def migrated_db(database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Postgres freshly migrated to head."""
    monkeypatch.setenv("DATABASE_URL", database_url)
    await db_helpers.reset_schema(database_url)
    await db_helpers.upgrade("head")


@pytest.fixture
async def app_no_db() -> AsyncIterator[FastAPI]:
    app = create_app(make_settings())
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def app_db(database_url: str) -> AsyncIterator[FastAPI]:
    app = create_app(make_settings(database_url=database_url))
    async with app.router.lifespan_context(app):
        yield app
