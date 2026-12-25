from collections.abc import Callable
from typing import Any

import asyncpg
import httpx
import pytest

from tests.helpers import category, new_id

pytestmark = pytest.mark.integration

Headers = Callable[[str], dict[str, str]]


async def put_category(
    api: httpx.AsyncClient, headers: dict[str, str], body: dict[str, Any] | None = None
) -> httpx.Response:
    return await api.put(f"/api/v1/categories/{new_id()}", headers=headers, json=body or category())


async def test_create_and_list(api: httpx.AsyncClient, as_user: Headers) -> None:
    r = await put_category(
        api, as_user(), category("Food", icon="utensils", color="#F97316", sort_order=1)
    )
    assert r.status_code == 201
    body = r.json()
    assert (body["name"], body["kind"], body["icon"], body["color"]) == (
        "Food",
        "EXPENSE",
        "utensils",
        "#F97316",
    )
    assert body["is_active"] is True
    assert body["version"] == 1
    assert "parent_id" not in body  # subcategories are not exposed in MVP 1
    listing = await api.get("/api/v1/categories", headers=as_user())
    assert [c["id"] for c in listing.json()] == [body["id"]]


async def test_inactive_categories_are_hidden_unless_requested(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    await put_category(api, as_user(), category("Food"))
    flat = (await put_category(api, as_user(), category("Flat", is_active=False))).json()
    default = await api.get("/api/v1/categories", headers=as_user())
    everything = await api.get("/api/v1/categories?include_inactive=true", headers=as_user())
    assert [c["name"] for c in default.json()] == ["Food"]
    assert {c["name"] for c in everything.json()} == {"Food", "Flat"}
    assert flat["is_active"] is False


async def test_deactivating_through_patch_hides_it(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    created = (await put_category(api, as_user(), category("Home"))).json()
    r = await api.patch(
        f"/api/v1/categories/{created['id']}", headers=as_user(), json={"is_active": False}
    )
    assert r.json()["is_active"] is False
    assert (await api.get("/api/v1/categories", headers=as_user())).json() == []


async def test_inactive_categories_remain_editable(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    created = (await put_category(api, as_user(), category("Home", is_active=False))).json()
    r = await api.patch(
        f"/api/v1/categories/{created['id']}", headers=as_user(), json={"color": "#112233"}
    )
    assert r.status_code == 200
    assert r.json()["color"] == "#112233"


async def test_put_replay_is_idempotent(api: httpx.AsyncClient, as_user: Headers) -> None:
    category_id = new_id()
    first = await api.put(f"/api/v1/categories/{category_id}", headers=as_user(), json=category())
    again = await api.put(f"/api/v1/categories/{category_id}", headers=as_user(), json=category())
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json()


async def test_kind_cannot_change(api: httpx.AsyncClient, as_user: Headers) -> None:
    category_id = new_id()
    await api.put(f"/api/v1/categories/{category_id}", headers=as_user(), json=category())
    r = await api.put(
        f"/api/v1/categories/{category_id}", headers=as_user(), json=category(kind="INVESTMENT")
    )
    assert r.status_code == 409
    assert r.json()["code"] == "CATEGORY_KIND_IMMUTABLE"
    patch = await api.patch(
        f"/api/v1/categories/{category_id}", headers=as_user(), json={"kind": "INVESTMENT"}
    )
    assert patch.status_code == 422


async def test_investment_kind(api: httpx.AsyncClient, as_user: Headers) -> None:
    r = await put_category(api, as_user(), category("Investment", "INVESTMENT"))
    assert r.json()["kind"] == "INVESTMENT"


async def test_duplicate_name_is_rejected_case_insensitively(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    first = (await put_category(api, as_user(), category("Food"))).json()
    r = await put_category(api, as_user(), category("FOOD"))
    assert r.status_code == 409
    assert (r.json()["code"], r.json()["existing_id"]) == ("DUPLICATE_NAME", first["id"])


async def test_renaming_onto_an_existing_name_is_rejected(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    await put_category(api, as_user(), category("Food"))
    other = (await put_category(api, as_user(), category("Travel"))).json()
    r = await api.patch(
        f"/api/v1/categories/{other['id']}", headers=as_user(), json={"name": "food"}
    )
    assert r.status_code == 409
    assert r.json()["code"] == "DUPLICATE_NAME"


async def test_delete_is_a_soft_delete(
    api: httpx.AsyncClient, as_user: Headers, admin_conn: asyncpg.Connection
) -> None:
    created = (await put_category(api, as_user(), category("Food"))).json()
    r = await api.delete(f"/api/v1/categories/{created['id']}", headers=as_user())
    assert r.status_code == 204
    assert (
        await api.get("/api/v1/categories?include_inactive=true", headers=as_user())
    ).json() == []
    row = await admin_conn.fetchrow("SELECT deleted_at, version, server_seq FROM app.categories")
    assert row["deleted_at"] is not None  # tombstone kept so sync can propagate the delete
    assert (row["version"], row["server_seq"]) == (2, 2)


async def test_deleting_twice_or_unknown_is_404(api: httpx.AsyncClient, as_user: Headers) -> None:
    created = (await put_category(api, as_user(), category("Food"))).json()
    await api.delete(f"/api/v1/categories/{created['id']}", headers=as_user())
    assert (
        await api.delete(f"/api/v1/categories/{created['id']}", headers=as_user())
    ).status_code == 404
    assert (
        await api.delete(f"/api/v1/categories/{new_id()}", headers=as_user())
    ).status_code == 404


async def test_a_name_can_be_reused_after_delete(api: httpx.AsyncClient, as_user: Headers) -> None:
    created = (await put_category(api, as_user(), category("Food"))).json()
    await api.delete(f"/api/v1/categories/{created['id']}", headers=as_user())
    assert (await put_category(api, as_user(), category("Food"))).status_code == 201


async def test_delete_is_blocked_while_referenced(
    api: httpx.AsyncClient, as_user: Headers, admin_conn: asyncpg.Connection
) -> None:
    parent = (await put_category(api, as_user(), category("Food"))).json()
    user_id = await admin_conn.fetchval("SELECT id FROM app.users")
    # Subcategories are not creatable through the API yet, so arrange a reference directly.
    await admin_conn.execute(
        "INSERT INTO app.categories"
        " (id, user_id, server_seq, client_updated_at, name, kind, parent_id)"
        " VALUES (gen_random_uuid(), $1, 99, now(), 'Snacks', 'EXPENSE', $2::uuid)",
        user_id,
        parent["id"],
    )
    r = await api.delete(f"/api/v1/categories/{parent['id']}", headers=as_user())
    assert r.status_code == 409
    assert r.json()["code"] == "CATEGORY_IN_USE"
    # Deactivating is the supported alternative.
    patch = await api.patch(
        f"/api/v1/categories/{parent['id']}", headers=as_user(), json={"is_active": False}
    )
    assert patch.status_code == 200


async def test_put_for_a_deleted_id_restores_it(api: httpx.AsyncClient, as_user: Headers) -> None:
    category_id = new_id()
    await api.put(f"/api/v1/categories/{category_id}", headers=as_user(), json=category("Food"))
    await api.delete(f"/api/v1/categories/{category_id}", headers=as_user())
    r = await api.put(f"/api/v1/categories/{category_id}", headers=as_user(), json=category("Food"))
    assert r.status_code == 200
    assert [c["id"] for c in (await api.get("/api/v1/categories", headers=as_user())).json()] == [
        category_id
    ]


async def test_restoring_onto_a_taken_name_is_a_conflict(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    old_id = new_id()
    await api.put(f"/api/v1/categories/{old_id}", headers=as_user(), json=category("Food"))
    await api.delete(f"/api/v1/categories/{old_id}", headers=as_user())
    await put_category(api, as_user(), category("Food"))  # a new live "Food"
    r = await api.put(f"/api/v1/categories/{old_id}", headers=as_user(), json=category("Food"))
    assert r.status_code == 409
    assert r.json()["code"] == "DUPLICATE_NAME"


@pytest.mark.parametrize(
    "body",
    [
        {"name": "", "kind": "EXPENSE"},
        {"name": "x" * 61, "kind": "EXPENSE"},
        {"name": "ok", "kind": "INCOME"},
        {"name": "ok"},
        {"name": "ok", "kind": "EXPENSE", "color": "red"},
        {"name": "ok", "kind": "EXPENSE", "color": "#12345"},
        {"name": "ok", "kind": "EXPENSE", "color": "#GGGGGG"},
        {"name": "ok", "kind": "EXPENSE", "icon": ""},
        {"name": "ok", "kind": "EXPENSE", "icon": "i" * 41},
        {"name": "ok", "kind": "EXPENSE", "sort_order": -5},
        {"name": "ok", "kind": "EXPENSE", "parent_id": "00000000-0000-0000-0000-000000000000"},
        {"name": "ok", "kind": "EXPENSE", "notion_page_id": "abc"},
    ],
)
async def test_invalid_bodies(
    api: httpx.AsyncClient, as_user: Headers, body: dict[str, Any]
) -> None:
    r = await api.put(f"/api/v1/categories/{new_id()}", headers=as_user(), json=body)
    assert r.status_code == 422
    assert r.json()["code"] == "VALIDATION_ERROR"


async def test_patch_null_name_is_rejected(api: httpx.AsyncClient, as_user: Headers) -> None:
    created = (await put_category(api, as_user())).json()
    r = await api.patch(
        f"/api/v1/categories/{created['id']}", headers=as_user(), json={"name": None}
    )
    assert r.status_code == 422
