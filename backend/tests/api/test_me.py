import asyncio
import json

import asyncpg
import pytest
from fastapi import FastAPI

from tests.conftest import bearer, client_for
from tests.jwt_factory import JwtFactory

pytestmark = pytest.mark.integration


async def test_missing_token_is_401_problem_json(api_app: FastAPI) -> None:
    async with client_for(api_app) as client:
        r = await client.get("/api/v1/me")
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.headers["www-authenticate"] == "Bearer"
    assert r.json()["code"] == "AUTH_REQUIRED"


async def test_wrong_scheme_is_401(api_app: FastAPI) -> None:
    async with client_for(api_app) as client:
        r = await client.get("/api/v1/me", headers={"Authorization": "Basic dXNlcjpwYXNz"})
    assert r.status_code == 401
    assert r.json()["code"] == "AUTH_REQUIRED"


async def test_garbage_token_is_401(api_app: FastAPI) -> None:
    async with client_for(api_app) as client:
        r = await client.get("/api/v1/me", headers=bearer("not-a-jwt"))
    assert r.status_code == 401
    assert r.json()["code"] == "AUTH_INVALID_TOKEN"


async def test_expired_token_has_its_own_code(api_app: FastAPI, jwt_factory: JwtFactory) -> None:
    async with client_for(api_app) as client:
        r = await client.get("/api/v1/me", headers=bearer(jwt_factory.token(expires_in=-120)))
    assert r.status_code == 401
    assert r.json()["code"] == "AUTH_TOKEN_EXPIRED"


@pytest.mark.parametrize(
    "overrides", [{"audience": "anon"}, {"issuer": "https://evil.test/auth/v1"}]
)
async def test_wrong_audience_or_issuer_is_401(
    api_app: FastAPI, jwt_factory: JwtFactory, overrides: dict[str, str]
) -> None:
    async with client_for(api_app) as client:
        r = await client.get("/api/v1/me", headers=bearer(jwt_factory.token(**overrides)))  # type: ignore[arg-type]
    assert r.status_code == 401
    assert r.json()["code"] == "AUTH_INVALID_TOKEN"


async def test_jwks_outage_is_503_retryable(api_app: FastAPI, jwt_factory: JwtFactory) -> None:
    jwt_factory.fail_fetch = True
    async with client_for(api_app) as client:
        r = await client.get("/api/v1/me", headers=bearer(jwt_factory.token()))
    assert r.status_code == 503
    assert r.json()["code"] == "AUTH_UNAVAILABLE"
    assert r.json()["retryable"] is True
    assert r.headers["retry-after"] == "5"


async def test_first_call_provisions_user_and_sync_state(
    api_app: FastAPI, jwt_factory: JwtFactory, admin_conn: asyncpg.Connection
) -> None:
    token = jwt_factory.token("sub-new", email="new@example.com")
    async with client_for(api_app) as client:
        r = await client.get("/api/v1/me", headers=bearer(token))
    assert r.status_code == 200
    body = r.json()
    assert body["email"] == "new@example.com"
    assert body["timezone"] == "Asia/Kolkata"
    assert body["base_currency"] == "INR"
    assert body["display_name"] is None
    assert set(body) == {"id", "email", "display_name", "timezone", "base_currency", "created_at"}

    row = await admin_conn.fetchrow("SELECT * FROM app.users")
    assert str(row["id"]) == body["id"]
    assert row["auth_subject"] == "sub-new"
    state = await admin_conn.fetchrow("SELECT * FROM app.user_sync_state")
    assert state["user_id"] == row["id"]
    assert state["last_seq"] == 0


async def test_second_call_reuses_the_same_user(
    api_app: FastAPI, jwt_factory: JwtFactory, admin_conn: asyncpg.Connection
) -> None:
    async with client_for(api_app) as client:
        first = await client.get("/api/v1/me", headers=bearer(jwt_factory.token("sub-1")))
        second = await client.get("/api/v1/me", headers=bearer(jwt_factory.token("sub-1")))
    assert first.json()["id"] == second.json()["id"]
    assert await admin_conn.fetchval("SELECT count(*) FROM app.users") == 1


async def test_concurrent_first_requests_create_exactly_one_user(
    api_app: FastAPI, jwt_factory: JwtFactory, admin_conn: asyncpg.Connection
) -> None:
    token = jwt_factory.token("racer")
    async with client_for(api_app) as client:
        responses = await asyncio.gather(
            *(client.get("/api/v1/me", headers=bearer(token)) for _ in range(12))
        )
    assert {r.status_code for r in responses} == {200}
    assert len({r.json()["id"] for r in responses}) == 1
    assert await admin_conn.fetchval("SELECT count(*) FROM app.users") == 1
    assert await admin_conn.fetchval("SELECT count(*) FROM app.user_sync_state") == 1


async def test_two_subjects_get_two_separate_users(
    api_app: FastAPI, jwt_factory: JwtFactory
) -> None:
    async with client_for(api_app) as client:
        a = await client.get("/api/v1/me", headers=bearer(jwt_factory.token("a", email="a@x.io")))
        b = await client.get("/api/v1/me", headers=bearer(jwt_factory.token("b", email="b@x.io")))
    assert a.json()["id"] != b.json()["id"]
    assert (a.json()["email"], b.json()["email"]) == ("a@x.io", "b@x.io")


async def test_email_change_in_token_is_picked_up(
    api_app: FastAPI, jwt_factory: JwtFactory
) -> None:
    async with client_for(api_app) as client:
        await client.get("/api/v1/me", headers=bearer(jwt_factory.token("s", email="old@x.io")))
        r = await client.get("/api/v1/me", headers=bearer(jwt_factory.token("s", email="new@x.io")))
    assert r.json()["email"] == "new@x.io"


async def test_user_id_cannot_be_chosen_by_the_client(
    api_app: FastAPI, jwt_factory: JwtFactory
) -> None:
    async with client_for(api_app) as client:
        victim = await client.get("/api/v1/me", headers=bearer(jwt_factory.token("victim")))
        r = await client.get(
            f"/api/v1/me?user_id={victim.json()['id']}",
            headers={**bearer(jwt_factory.token("attacker")), "X-User-Id": victim.json()["id"]},
        )
    assert r.json()["id"] != victim.json()["id"]


async def test_patch_updates_profile(
    api_app: FastAPI, jwt_factory: JwtFactory, admin_conn: asyncpg.Connection
) -> None:
    h = bearer(jwt_factory.token("p"))
    async with client_for(api_app) as client:
        before = (await client.get("/api/v1/me", headers=h)).json()
        r = await client.patch(
            "/api/v1/me", headers=h, json={"display_name": "  Giri  ", "timezone": "Asia/Kolkata"}
        )
        again = (await client.get("/api/v1/me", headers=h)).json()
    assert r.status_code == 200
    assert r.json()["display_name"] == "Giri"
    assert again["display_name"] == "Giri"
    assert again["id"] == before["id"]
    row = await admin_conn.fetchrow("SELECT created_at, updated_at FROM app.users")
    assert row["updated_at"] > row["created_at"]


async def test_patch_changes_only_what_is_sent(api_app: FastAPI, jwt_factory: JwtFactory) -> None:
    h = bearer(jwt_factory.token("p2"))
    async with client_for(api_app) as client:
        await client.patch("/api/v1/me", headers=h, json={"display_name": "Name"})
        r = await client.patch("/api/v1/me", headers=h, json={"timezone": "Europe/London"})
    assert r.json()["display_name"] == "Name"
    assert r.json()["timezone"] == "Europe/London"


async def test_patch_null_display_name_clears_it(api_app: FastAPI, jwt_factory: JwtFactory) -> None:
    h = bearer(jwt_factory.token("p3"))
    async with client_for(api_app) as client:
        await client.patch("/api/v1/me", headers=h, json={"display_name": "Name"})
        r = await client.patch("/api/v1/me", headers=h, json={"display_name": None})
    assert r.status_code == 200
    assert r.json()["display_name"] is None


async def test_patch_empty_body_is_a_no_op(api_app: FastAPI, jwt_factory: JwtFactory) -> None:
    h = bearer(jwt_factory.token("p4"))
    async with client_for(api_app) as client:
        before = (await client.get("/api/v1/me", headers=h)).json()
        r = await client.patch("/api/v1/me", headers=h, json={})
    assert r.status_code == 200
    assert r.json() == before


@pytest.mark.parametrize(
    "payload",
    [
        {"timezone": "Mars/Olympus"},
        {"timezone": "../../etc/passwd"},
        {"timezone": ""},
        {"timezone": None},
        {"display_name": "   "},
        {"display_name": "x" * 81},
        {"base_currency": "USD"},
        {"email": "evil@x.io"},
        {"id": "00000000-0000-0000-0000-000000000000"},
    ],
)
async def test_patch_rejects_invalid_input(
    api_app: FastAPI, jwt_factory: JwtFactory, payload: dict[str, object]
) -> None:
    async with client_for(api_app) as client:
        r = await client.patch("/api/v1/me", headers=bearer(jwt_factory.token()), json=payload)
    assert r.status_code == 422
    assert r.json()["code"] == "VALIDATION_ERROR"


async def test_patch_requires_auth(api_app: FastAPI) -> None:
    async with client_for(api_app) as client:
        r = await client.patch("/api/v1/me", json={"display_name": "x"})
    assert r.status_code == 401


async def test_one_user_cannot_modify_another(
    api_app: FastAPI, jwt_factory: JwtFactory, admin_conn: asyncpg.Connection
) -> None:
    async with client_for(api_app) as client:
        await client.patch(
            "/api/v1/me", headers=bearer(jwt_factory.token("alice")), json={"display_name": "Alice"}
        )
        await client.patch(
            "/api/v1/me", headers=bearer(jwt_factory.token("bob")), json={"display_name": "Bob"}
        )
    rows = await admin_conn.fetch("SELECT auth_subject, display_name FROM app.users ORDER BY 1")
    assert [(r["auth_subject"], r["display_name"]) for r in rows] == [
        ("alice", "Alice"),
        ("bob", "Bob"),
    ]


async def test_deleted_user_is_forbidden(
    api_app: FastAPI, jwt_factory: JwtFactory, admin_conn: asyncpg.Connection
) -> None:
    h = bearer(jwt_factory.token("gone"))
    async with client_for(api_app) as client:
        await client.get("/api/v1/me", headers=h)
        await admin_conn.execute("UPDATE app.users SET deleted_at = now()")
        r = await client.get("/api/v1/me", headers=h)
    assert r.status_code == 403
    assert r.json()["code"] == "USER_DELETED"


async def test_health_stays_public(api_app: FastAPI) -> None:
    async with client_for(api_app) as client:
        live = await client.get("/api/v1/health/live")
        ready = await client.get("/api/v1/health/ready")
    assert live.status_code == 200
    assert ready.status_code == 200  # app_rw can read the revision table


async def test_tokens_and_emails_never_reach_the_logs(
    api_app: FastAPI, jwt_factory: JwtFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    token = jwt_factory.token("log-sub", email="private.person@example.com")
    async with client_for(api_app) as client:
        await client.get("/api/v1/me", headers=bearer(token))
        await client.patch(
            "/api/v1/me", headers=bearer(token), json={"display_name": "Secret Name"}
        )
        await client.get("/api/v1/me", headers=bearer("bad.token.value"))
    out = capsys.readouterr().out
    assert any(json.loads(x)["event"] == "request" for x in out.splitlines() if x.startswith("{"))
    for secret in (token, token.split(".")[1], "private.person@example.com", "Secret Name"):
        assert secret not in out
