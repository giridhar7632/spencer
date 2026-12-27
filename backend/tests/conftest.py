import os
import shutil
import tempfile
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path

import asyncpg
import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.engine import make_url

from app.core.config import Settings, get_settings
from app.core.security import TokenVerifier
from app.main import create_app
from tests import db_helpers
from tests.jwt_factory import JwtFactory
from tests.ledger_setup import Ledger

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
    # A high rate limit, so suites that make many requests as one user aren't throttled;
    # tests/api/test_hardening.py sets its own.
    base: dict[str, object] = {
        "environment": "test",
        "database_url": UNREACHABLE_DB,
        "rate_limit_burst": 100_000,
        "rate_limit_per_minute": 100_000,
    }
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


APP_RW_PASSWORD = "app_rw_test"


@pytest.fixture(scope="session")
def _jwt_factory_session() -> JwtFactory:
    return JwtFactory()  # RSA key generation is slow, so build once per session


@pytest.fixture
def jwt_factory(_jwt_factory_session: JwtFactory) -> JwtFactory:
    _jwt_factory_session.reset()
    return _jwt_factory_session


@pytest.fixture
async def app_rw_url(database_url: str, migrated_db: None) -> str:
    """Migrated DB plus a login for the restricted runtime role the API uses in production."""
    conn = await asyncpg.connect(database_url.replace("+asyncpg", ""))
    try:
        await conn.execute(f"ALTER ROLE app_rw LOGIN PASSWORD '{APP_RW_PASSWORD}'")
    finally:
        await conn.close()
    url = make_url(database_url).set(username="app_rw", password=APP_RW_PASSWORD)
    return url.render_as_string(hide_password=False)


@pytest.fixture
async def admin_conn(database_url: str, migrated_db: None) -> AsyncIterator[asyncpg.Connection]:
    """Superuser connection for arranging data and asserting on it (bypasses RLS)."""
    conn = await asyncpg.connect(database_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


@pytest.fixture
async def api_app(app_rw_url: str, jwt_factory: JwtFactory) -> AsyncIterator[FastAPI]:
    """The real app, connected as app_rw, verifying tokens from the fake Supabase."""
    settings = make_settings(database_url=app_rw_url, supabase_url="https://test.supabase.co")
    verifier = TokenVerifier(settings, fetcher=jwt_factory.fetcher)
    app = create_app(settings, token_verifier=verifier)
    async with app.router.lifespan_context(app):
        yield app


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def api(api_app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with client_for(api_app) as client:
        yield client


@pytest.fixture
def as_user(jwt_factory: JwtFactory) -> Callable[[str], dict[str, str]]:
    """Auth headers for a named test user (created on first request via JIT provisioning)."""

    def headers(name: str = "alice") -> dict[str, str]:
        return bearer(jwt_factory.token(f"sub-{name}", email=f"{name}@example.com"))

    return headers


@pytest.fixture
async def make_user(admin_conn: asyncpg.Connection) -> Callable[[str], Awaitable[uuid.UUID]]:
    """Insert a user plus sync state directly (no HTTP), for DB-level tests."""

    async def create(subject: str = "sub-x") -> uuid.UUID:
        user_id = uuid.uuid4()
        await admin_conn.execute(
            "INSERT INTO app.users (id, auth_subject) VALUES ($1, $2)", user_id, subject
        )
        await admin_conn.execute("INSERT INTO app.user_sync_state (user_id) VALUES ($1)", user_id)
        return user_id

    return create


@pytest.fixture
async def ledger(api: httpx.AsyncClient, as_user: Callable[[str], dict[str, str]]) -> Ledger:
    from tests.ledger_setup import make_ledger

    return await make_ledger(api, as_user("alice"))
