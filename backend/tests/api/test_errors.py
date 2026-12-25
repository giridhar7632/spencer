import re

from fastapi import FastAPI
from pydantic import BaseModel

from app.core.errors import AppError, ConflictError
from tests.conftest import client_for


class Body(BaseModel):
    amount_paise: int


class LedgerBroken(AppError):
    status_code = 422
    code = "LEDGER_INVALID_TRANSFER"
    title = "Invalid transfer"


def add_test_routes(app: FastAPI) -> None:
    @app.get("/_t/app-error")
    async def app_error() -> None:
        raise LedgerBroken("from and to account are the same", field="to_account_id")

    @app.get("/_t/conflict")
    async def conflict() -> None:
        raise ConflictError()

    @app.get("/_t/boom")
    async def boom() -> None:
        raise RuntimeError("db password is hunter2")

    @app.post("/_t/body")
    async def body(payload: Body) -> Body:
        return payload


async def test_app_error_maps_to_problem_json_with_stable_code(app_no_db: FastAPI) -> None:
    add_test_routes(app_no_db)
    async with client_for(app_no_db) as client:
        r = await client.get("/_t/app-error")
    assert r.status_code == 422
    assert r.headers["content-type"].startswith("application/problem+json")
    body = r.json()
    assert body["code"] == "LEDGER_INVALID_TRANSFER"
    assert body["title"] == "Invalid transfer"
    assert body["detail"] == "from and to account are the same"
    assert body["field"] == "to_account_id"
    assert body["retryable"] is False
    assert body["status"] == 422
    assert body["request_id"] == r.headers["x-request-id"]


async def test_default_conflict_error_shape(app_no_db: FastAPI) -> None:
    add_test_routes(app_no_db)
    async with client_for(app_no_db) as client:
        r = await client.get("/_t/conflict")
    assert r.status_code == 409
    assert r.json()["code"] == "CONFLICT"


async def test_unknown_route_is_problem_json_404(app_no_db: FastAPI) -> None:
    async with client_for(app_no_db) as client:
        r = await client.get("/api/v1/nope")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["code"] == "NOT_FOUND"


async def test_validation_error_does_not_echo_submitted_values(app_no_db: FastAPI) -> None:
    add_test_routes(app_no_db)
    async with client_for(app_no_db) as client:
        r = await client.post("/_t/body", json={"amount_paise": "123456-secret"})
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert body["errors"][0]["loc"] == ["body", "amount_paise"]
    assert "123456-secret" not in r.text


async def test_unhandled_exception_returns_generic_500_without_leaking(
    app_no_db: FastAPI,
) -> None:
    add_test_routes(app_no_db)
    async with client_for(app_no_db) as client:
        r = await client.get("/_t/boom")
    assert r.status_code == 500
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["code"] == "INTERNAL_ERROR"
    assert "hunter2" not in r.text


async def test_request_id_generated_when_absent(app_no_db: FastAPI) -> None:
    async with client_for(app_no_db) as client:
        r = await client.get("/api/v1/health/live")
    assert re.fullmatch(r"[0-9a-f]{32}", r.headers["x-request-id"])


async def test_valid_request_id_is_echoed(app_no_db: FastAPI) -> None:
    async with client_for(app_no_db) as client:
        r = await client.get("/api/v1/health/live", headers={"X-Request-ID": "abc-12345-xyz"})
    assert r.headers["x-request-id"] == "abc-12345-xyz"


async def test_malformed_request_id_is_replaced(app_no_db: FastAPI) -> None:
    async with client_for(app_no_db) as client:
        r = await client.get("/api/v1/health/live", headers={"X-Request-ID": "bad id\twith spaces"})
    assert r.headers["x-request-id"] != "bad id\twith spaces"
    assert re.fullmatch(r"[0-9a-f]{32}", r.headers["x-request-id"])
