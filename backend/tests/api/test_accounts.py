from collections.abc import Callable
from typing import Any

import asyncpg
import httpx
import pytest

from tests.helpers import account, new_id

pytestmark = pytest.mark.integration

Headers = Callable[[str], dict[str, str]]


async def put_account(
    api: httpx.AsyncClient, headers: dict[str, str], body: dict[str, Any] | None = None
) -> httpx.Response:
    return await api.put(f"/api/v1/accounts/{new_id()}", headers=headers, json=body or account())


async def test_create_returns_201_and_the_stored_representation(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    account_id = new_id()
    r = await api.put(
        f"/api/v1/accounts/{account_id}",
        headers=as_user("alice"),
        json=account(
            "Axis Card",
            "CREDIT_CARD",
            institution="Axis",
            opening_balance_paise=-125000,
            opening_balance_on="2026-01-01",
            sort_order=2,
        ),
    )
    assert r.status_code == 201
    body = r.json()
    assert body["id"] == account_id
    assert body["name"] == "Axis Card"
    assert body["type"] == "CREDIT_CARD"
    assert body["opening_balance_paise"] == -125000  # a card can start with money owed
    assert body["opening_balance_on"] == "2026-01-01"
    assert body["is_archived"] is False
    assert body["version"] == 1
    assert "server_seq" not in body
    assert "user_id" not in body


async def test_put_replay_is_idempotent_and_does_not_bump_the_version(
    api: httpx.AsyncClient, as_user: Headers, admin_conn: asyncpg.Connection
) -> None:
    account_id = new_id()
    first = await api.put(f"/api/v1/accounts/{account_id}", headers=as_user(), json=account())
    seq_after_create = await admin_conn.fetchval("SELECT last_seq FROM app.user_sync_state")
    replay = await api.put(f"/api/v1/accounts/{account_id}", headers=as_user(), json=account())
    assert (first.status_code, replay.status_code) == (201, 200)
    assert replay.json() == first.json()
    assert await admin_conn.fetchval("SELECT last_seq FROM app.user_sync_state") == seq_after_create


async def test_put_with_changes_bumps_version_and_sequence(
    api: httpx.AsyncClient, as_user: Headers, admin_conn: asyncpg.Connection
) -> None:
    account_id = new_id()
    await api.put(f"/api/v1/accounts/{account_id}", headers=as_user(), json=account())
    r = await api.put(
        f"/api/v1/accounts/{account_id}", headers=as_user(), json=account("Renamed", "BANK")
    )
    assert r.status_code == 200
    assert (r.json()["name"], r.json()["version"]) == ("Renamed", 2)
    row = await admin_conn.fetchrow("SELECT version, server_seq FROM app.accounts")
    assert (row["version"], row["server_seq"]) == (2, 2)


async def test_get_one_and_list(api: httpx.AsyncClient, as_user: Headers) -> None:
    a = (await put_account(api, as_user(), account("B account", sort_order=2))).json()
    b = (await put_account(api, as_user(), account("A account", sort_order=1))).json()
    one = await api.get(f"/api/v1/accounts/{a['id']}", headers=as_user())
    listing = await api.get("/api/v1/accounts", headers=as_user())
    assert one.json() == a
    assert [x["id"] for x in listing.json()] == [b["id"], a["id"]]  # by sort_order, then name


async def test_unknown_account_is_404(api: httpx.AsyncClient, as_user: Headers) -> None:
    r = await api.get(f"/api/v1/accounts/{new_id()}", headers=as_user())
    assert r.status_code == 404
    assert r.json()["code"] == "NOT_FOUND"


async def test_duplicate_name_is_case_insensitive_and_reports_the_existing_id(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    existing = (await put_account(api, as_user(), account("HDFC Savings"))).json()
    r = await put_account(api, as_user(), account("hdfc savings"))
    assert r.status_code == 409
    assert r.json()["code"] == "DUPLICATE_NAME"
    assert r.json()["existing_id"] == existing["id"]


async def test_two_users_may_use_the_same_name(api: httpx.AsyncClient, as_user: Headers) -> None:
    assert (await put_account(api, as_user("alice"))).status_code == 201
    assert (await put_account(api, as_user("bob"))).status_code == 201


async def test_patch_changes_only_sent_fields(api: httpx.AsyncClient, as_user: Headers) -> None:
    created = (await put_account(api, as_user(), account(institution="HDFC"))).json()
    r = await api.patch(
        f"/api/v1/accounts/{created['id']}", headers=as_user(), json={"name": "Primary"}
    )
    assert r.status_code == 200
    assert (r.json()["name"], r.json()["institution"], r.json()["version"]) == (
        "Primary",
        "HDFC",
        2,
    )


async def test_patch_null_clears_nullable_fields(api: httpx.AsyncClient, as_user: Headers) -> None:
    created = (await put_account(api, as_user(), account(institution="HDFC"))).json()
    r = await api.patch(
        f"/api/v1/accounts/{created['id']}", headers=as_user(), json={"institution": None}
    )
    assert r.json()["institution"] is None


async def test_patch_that_changes_nothing_does_not_bump_version(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    created = (await put_account(api, as_user())).json()
    same = await api.patch(
        f"/api/v1/accounts/{created['id']}", headers=as_user(), json={"name": created["name"]}
    )
    empty = await api.patch(f"/api/v1/accounts/{created['id']}", headers=as_user(), json={})
    assert same.json()["version"] == empty.json()["version"] == 1


async def test_patch_unknown_account_is_404(api: httpx.AsyncClient, as_user: Headers) -> None:
    r = await api.patch(f"/api/v1/accounts/{new_id()}", headers=as_user(), json={"name": "x"})
    assert r.status_code == 404


async def test_archive_hides_from_default_list_and_is_idempotent(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    created = (await put_account(api, as_user())).json()
    first = await api.post(f"/api/v1/accounts/{created['id']}/archive", headers=as_user())
    again = await api.post(f"/api/v1/accounts/{created['id']}/archive", headers=as_user())
    assert first.json()["is_archived"] is True
    assert again.json()["version"] == first.json()["version"]
    assert (await api.get("/api/v1/accounts", headers=as_user())).json() == []
    with_archived = await api.get("/api/v1/accounts?include_archived=true", headers=as_user())
    assert [a["id"] for a in with_archived.json()] == [created["id"]]


async def test_unarchive_through_patch(api: httpx.AsyncClient, as_user: Headers) -> None:
    created = (await put_account(api, as_user())).json()
    await api.post(f"/api/v1/accounts/{created['id']}/archive", headers=as_user())
    r = await api.patch(
        f"/api/v1/accounts/{created['id']}", headers=as_user(), json={"is_archived": False}
    )
    assert r.json()["is_archived"] is False


@pytest.mark.parametrize(
    "body",
    [
        {"name": "", "type": "BANK"},
        {"name": "   ", "type": "BANK"},
        {"name": "x" * 61, "type": "BANK"},
        {"name": "ok", "type": "WALLET"},
        {"name": "ok"},
        {"type": "BANK"},
        {"name": "ok", "type": "BANK", "opening_balance_paise": 12.5},
        {"name": "ok", "type": "BANK", "opening_balance_paise": "100"},
        {"name": "ok", "type": "BANK", "opening_balance_paise": 10**13 + 1},
        {"name": "ok", "type": "BANK", "opening_balance_paise": -(10**13) - 1},
        {"name": "ok", "type": "BANK", "sort_order": -1},
        {"name": "ok", "type": "BANK", "opening_balance_on": "not-a-date"},
        {"name": "ok", "type": "BANK", "user_id": "00000000-0000-0000-0000-000000000000"},
        {"name": "ok", "type": "BANK", "version": 99},
    ],
)
async def test_put_rejects_invalid_bodies(
    api: httpx.AsyncClient, as_user: Headers, body: dict[str, Any]
) -> None:
    r = await api.put(f"/api/v1/accounts/{new_id()}", headers=as_user(), json=body)
    assert r.status_code == 422
    assert r.json()["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize(
    "body", [{"name": None}, {"type": None}, {"is_archived": None}, {"id": "x"}]
)
async def test_patch_rejects_invalid_bodies(
    api: httpx.AsyncClient, as_user: Headers, body: dict[str, Any]
) -> None:
    created = (await put_account(api, as_user())).json()
    r = await api.patch(f"/api/v1/accounts/{created['id']}", headers=as_user(), json=body)
    assert r.status_code == 422


async def test_malformed_id_in_path_is_422(api: httpx.AsyncClient, as_user: Headers) -> None:
    r = await api.put("/api/v1/accounts/not-a-uuid", headers=as_user(), json=account())
    assert r.status_code == 422


async def test_every_write_gets_the_next_sequence_number(
    api: httpx.AsyncClient, as_user: Headers, admin_conn: asyncpg.Connection
) -> None:
    for name in ("One", "Two", "Three"):
        await put_account(api, as_user(), account(name))
    seqs = await admin_conn.fetch("SELECT server_seq FROM app.accounts ORDER BY server_seq")
    assert [r["server_seq"] for r in seqs] == [1, 2, 3]


async def test_unauthenticated_requests_are_rejected(api: httpx.AsyncClient) -> None:
    assert (await api.get("/api/v1/accounts")).status_code == 401
    assert (await api.put(f"/api/v1/accounts/{new_id()}", json=account())).status_code == 401
