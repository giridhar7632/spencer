from collections.abc import Callable
from typing import Any

import httpx
import pytest

from tests.helpers import account, new_id

pytestmark = pytest.mark.integration

Headers = Callable[[str], dict[str, str]]


async def put_trip(api: httpx.AsyncClient, h: dict[str, str], **body: Any) -> httpx.Response:
    return await api.put(f"/api/v1/trips/{new_id()}", headers=h, json={"name": "Mysore", **body})


async def put_source(api: httpx.AsyncClient, h: dict[str, str], **body: Any) -> httpx.Response:
    return await api.put(
        f"/api/v1/income-sources/{new_id()}", headers=h, json={"name": "Salary", **body}
    )


# ---- trips ---------------------------------------------------------------------------------


async def test_trip_create_with_and_without_dates(api: httpx.AsyncClient, as_user: Headers) -> None:
    bare = await put_trip(api, as_user(), name="Mysore")  # imported trips have no dates
    dated = await put_trip(
        api, as_user(), name="Goa", start_on="2026-03-01", end_on="2026-03-05", notes="beach"
    )
    assert bare.status_code == dated.status_code == 201
    assert (bare.json()["start_on"], bare.json()["end_on"]) == (None, None)
    assert dated.json()["notes"] == "beach"


async def test_trips_list_newest_first_undated_last(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    await put_trip(api, as_user(), name="Undated")
    await put_trip(api, as_user(), name="Old", start_on="2025-01-01")
    await put_trip(api, as_user(), name="New", start_on="2026-01-01")
    names = [t["name"] for t in (await api.get("/api/v1/trips", headers=as_user())).json()]
    assert names == ["New", "Old", "Undated"]


async def test_trip_replay_and_patch(api: httpx.AsyncClient, as_user: Headers) -> None:
    trip_id = new_id()
    body = {"name": "Goa", "start_on": "2026-03-01", "end_on": "2026-03-05"}
    first = await api.put(f"/api/v1/trips/{trip_id}", headers=as_user(), json=body)
    again = await api.put(f"/api/v1/trips/{trip_id}", headers=as_user(), json=body)
    assert again.json() == first.json()
    patched = await api.patch(f"/api/v1/trips/{trip_id}", headers=as_user(), json={"end_on": None})
    assert patched.json()["end_on"] is None
    assert patched.json()["version"] == 2


async def test_trip_dates_must_be_ordered(api: httpx.AsyncClient, as_user: Headers) -> None:
    r = await put_trip(api, as_user(), start_on="2026-03-05", end_on="2026-03-01")
    assert r.status_code == 422
    assert r.json()["code"] == "VALIDATION_ERROR"
    created = (await put_trip(api, as_user(), start_on="2026-03-01", end_on="2026-03-05")).json()
    patched = await api.patch(
        f"/api/v1/trips/{created['id']}", headers=as_user(), json={"end_on": "2026-02-01"}
    )
    assert patched.status_code == 422
    assert patched.json()["code"] == "TRIP_DATES_INVALID"


async def test_trip_duplicate_name(api: httpx.AsyncClient, as_user: Headers) -> None:
    first = (await put_trip(api, as_user(), name="Mysore")).json()
    r = await put_trip(api, as_user(), name="MYSORE")
    assert r.status_code == 409
    assert (r.json()["code"], r.json()["existing_id"]) == ("DUPLICATE_NAME", first["id"])


@pytest.mark.parametrize(
    "body",
    [
        {"name": ""},
        {"name": "x" * 81},
        {"name": "ok", "notes": "n" * 2001},
        {"start_on": "2026-01-01"},
    ],
)
async def test_trip_invalid_bodies(
    api: httpx.AsyncClient, as_user: Headers, body: dict[str, Any]
) -> None:
    r = await api.put(f"/api/v1/trips/{new_id()}", headers=as_user(), json=body)
    assert r.status_code == 422


async def test_trip_patch_unknown_is_404(api: httpx.AsyncClient, as_user: Headers) -> None:
    r = await api.patch(f"/api/v1/trips/{new_id()}", headers=as_user(), json={"name": "x"})
    assert r.status_code == 404


# ---- income sources ------------------------------------------------------------------------


async def test_income_source_with_default_account(api: httpx.AsyncClient, as_user: Headers) -> None:
    bank = (await api.put(f"/api/v1/accounts/{new_id()}", headers=as_user(), json=account())).json()
    r = await put_source(api, as_user(), default_account_id=bank["id"])
    assert r.status_code == 201
    assert r.json()["default_account_id"] == bank["id"]
    assert r.json()["is_active"] is True


async def test_income_source_without_account(api: httpx.AsyncClient, as_user: Headers) -> None:
    r = await put_source(api, as_user())
    assert r.status_code == 201
    assert r.json()["default_account_id"] is None


async def test_income_source_rejects_unusable_accounts(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    missing = await put_source(api, as_user(), default_account_id=new_id())
    assert (missing.status_code, missing.json()["code"]) == (422, "ACCOUNT_NOT_FOUND")
    bank = (await api.put(f"/api/v1/accounts/{new_id()}", headers=as_user(), json=account())).json()
    await api.post(f"/api/v1/accounts/{bank['id']}/archive", headers=as_user())
    archived = await put_source(api, as_user(), name="Freelance", default_account_id=bank["id"])
    assert (archived.status_code, archived.json()["code"]) == (422, "ACCOUNT_ARCHIVED")


async def test_income_source_list_get_patch(api: httpx.AsyncClient, as_user: Headers) -> None:
    a = (await put_source(api, as_user(), name="Salary")).json()
    await put_source(api, as_user(), name="Old gig", is_active=False)
    assert [
        s["name"] for s in (await api.get("/api/v1/income-sources", headers=as_user())).json()
    ] == ["Salary"]
    everything = await api.get("/api/v1/income-sources?include_inactive=true", headers=as_user())
    assert len(everything.json()) == 2
    assert (await api.get(f"/api/v1/income-sources/{a['id']}", headers=as_user())).json() == a
    patched = await api.patch(
        f"/api/v1/income-sources/{a['id']}", headers=as_user(), json={"is_active": False}
    )
    assert patched.json()["is_active"] is False
    assert (
        await api.get(f"/api/v1/income-sources/{new_id()}", headers=as_user())
    ).status_code == 404


async def test_income_source_can_clear_its_default_account(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    bank = (await api.put(f"/api/v1/accounts/{new_id()}", headers=as_user(), json=account())).json()
    created = (await put_source(api, as_user(), default_account_id=bank["id"])).json()
    r = await api.patch(
        f"/api/v1/income-sources/{created['id']}",
        headers=as_user(),
        json={"default_account_id": None},
    )
    assert r.json()["default_account_id"] is None


async def test_income_source_replay_and_duplicate_name(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    source_id = new_id()
    first = await api.put(
        f"/api/v1/income-sources/{source_id}", headers=as_user(), json={"name": "Salary"}
    )
    again = await api.put(
        f"/api/v1/income-sources/{source_id}", headers=as_user(), json={"name": "Salary"}
    )
    assert again.json() == first.json()
    dup = await put_source(api, as_user(), name="salary")
    assert (dup.status_code, dup.json()["code"]) == (409, "DUPLICATE_NAME")
