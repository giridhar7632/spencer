"""Per-user rate limits and request size limits (plan section 21)."""

from collections.abc import AsyncIterator, Callable

import pytest
from fastapi import FastAPI

from app.core.ratelimit import RateLimitedError, RateLimiter
from app.core.security import TokenVerifier
from app.main import create_app
from tests.conftest import client_for, make_settings
from tests.jwt_factory import JwtFactory


def test_token_bucket() -> None:
    now = [0.0]
    limiter = RateLimiter(per_minute=60, burst=3, clock=lambda: now[0])
    for _ in range(3):
        limiter.check("a")
    with pytest.raises(RateLimitedError) as caught:
        limiter.check("a")
    assert caught.value.extra_headers == {"Retry-After": "1"}
    limiter.check("b")  # keys don't share a bucket
    now[0] = 1.0  # one token back after a second at 60/min
    limiter.check("a")
    with pytest.raises(RateLimitedError):
        limiter.check("a")


def test_token_bucket_memory_is_bounded() -> None:
    limiter = RateLimiter(per_minute=60, burst=1, max_keys=2, clock=lambda: 0.0)
    for key in ("a", "b", "c"):
        limiter.check(key)
    limiter.check("a")  # "a" was dropped as least recently seen, so it starts full again


@pytest.fixture
async def strict_app(app_rw_url: str, jwt_factory: JwtFactory) -> AsyncIterator[FastAPI]:
    settings = make_settings(
        database_url=app_rw_url,
        supabase_url="https://test.supabase.co",
        rate_limit_burst=3,
        rate_limit_per_minute=1,
        max_request_bytes=2048,
    )
    app = create_app(settings, token_verifier=TokenVerifier(settings, fetcher=jwt_factory.fetcher))
    async with app.router.lifespan_context(app):
        yield app


@pytest.mark.integration
async def test_rate_limit_is_a_429_problem_per_user(
    strict_app: FastAPI, as_user: Callable[[str], dict[str, str]]
) -> None:
    async with client_for(strict_app) as api:
        for _ in range(3):
            assert (await api.get("/api/v1/me", headers=as_user("alice"))).status_code == 200
        r = await api.get("/api/v1/me", headers=as_user("alice"))
        assert r.status_code == 429
        assert r.headers["content-type"].startswith("application/problem+json")
        assert r.headers["retry-after"] == "60"
        assert (r.json()["code"], r.json()["retryable"]) == ("RATE_LIMITED", True)
        assert (await api.get("/api/v1/me", headers=as_user("bob"))).status_code == 200
        # Health checks are not authenticated and never limited.
        for _ in range(5):
            assert (await api.get("/api/v1/health/live")).status_code == 200


@pytest.mark.integration
async def test_request_size_limit(
    strict_app: FastAPI, as_user: Callable[[str], dict[str, str]]
) -> None:
    async with client_for(strict_app) as api:
        big = {"display_name": "x" * 5000}
        r = await api.patch("/api/v1/me", headers=as_user("alice"), json=big)
        assert r.status_code == 413
        assert r.headers["content-type"] == "application/problem+json"
        assert (r.json()["code"], r.json()["max_bytes"]) == ("REQUEST_TOO_LARGE", 2048)
        assert r.json()["request_id"]

        # A streamed body with no Content-Length is counted as it arrives.
        async def chunks() -> AsyncIterator[bytes]:
            yield b'{"display_name": "'
            for _ in range(10):
                yield b"y" * 500
            yield b'"}'

        r = await api.patch(
            "/api/v1/me",
            headers={**as_user("alice"), "content-type": "application/json"},
            content=chunks(),
        )
        assert (r.status_code, r.json()["code"]) == (413, "REQUEST_TOO_LARGE")

        # Uploads have their own, larger limit.
        csv = b"Name,Amount\n" + b"lunch,450\n" * 400  # about 4 KB, over the default 2 KB
        r = await api.post(
            "/api/v1/imports",
            headers=as_user("alice"),
            files={"file": ("notion.csv", csv, "text/csv")},
        )
        assert r.status_code != 413


async def test_size_limit_runs_before_auth_and_the_database() -> None:
    """The 413 comes from middleware, before routing: no token or database is needed."""
    app = create_app(make_settings(max_request_bytes=1024))
    async with client_for(app) as api:
        r = await api.post("/api/v1/sync/push", content=b"x" * 5000)
    assert r.status_code == 413
