import json

import pytest
from fastapi import FastAPI

from app.core.migrations import expected_head
from tests.conftest import client_for


async def test_live_does_not_need_the_database(app_no_db: FastAPI) -> None:
    async with client_for(app_no_db) as client:
        r = await client.get("/api/v1/health/live")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


async def test_ready_returns_503_when_database_is_down(app_no_db: FastAPI) -> None:
    async with client_for(app_no_db) as client:
        r = await client.get("/api/v1/health/ready")
    assert r.status_code == 503
    assert r.json() == {
        "status": "unavailable",
        "checks": {"database": "unreachable", "migrations": "unknown"},
    }


def test_expected_head_is_discoverable() -> None:
    head = expected_head()
    assert head is not None and head.isdigit()


@pytest.mark.integration
async def test_ready_ok_when_migrated(app_db: FastAPI, migrated_db: None) -> None:
    async with client_for(app_db) as client:
        r = await client.get("/api/v1/health/ready")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "checks": {"database": "ok", "migrations": "ok"}}


@pytest.mark.integration
async def test_ready_503_when_not_migrated(app_db: FastAPI, unmigrated_db: None) -> None:
    async with client_for(app_db) as client:
        r = await client.get("/api/v1/health/ready")
    assert r.status_code == 503
    assert r.json()["checks"] == {"database": "ok", "migrations": "not_at_head"}


async def test_access_log_has_route_template_and_no_query_string(
    app_no_db: FastAPI, capsys: pytest.CaptureFixture[str]
) -> None:
    async with client_for(app_no_db) as client:
        await client.get("/api/v1/health/live?amount=45000&q=secret")
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    access = [x for x in lines if x["event"] == "request"][-1]
    assert access["route"] == "/api/v1/health/live"
    assert access["status"] == 200
    assert access["method"] == "GET"
    assert "request_id" in access
    assert "secret" not in json.dumps(access)
    assert "45000" not in json.dumps(access)
