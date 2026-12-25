from collections.abc import Callable
from typing import Any

import httpx
import pytest

from tests.helpers import account, new_id

pytestmark = pytest.mark.integration

Headers = Callable[[str], dict[str, str]]
URL = "/api/v1/settings/payment-defaults"


async def make_account(
    api: httpx.AsyncClient, headers: dict[str, str], name: str, type_: str
) -> str:
    r = await api.put(f"/api/v1/accounts/{new_id()}", headers=headers, json=account(name, type_))
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def three_accounts(api: httpx.AsyncClient, h: dict[str, str]) -> dict[str, str]:
    return {
        "bank": await make_account(api, h, "HDFC Savings", "BANK"),
        "card": await make_account(api, h, "Axis Card", "CREDIT_CARD"),
        "cash": await make_account(api, h, "Wallet", "CASH"),
    }


def item(method: str, account_id: str, **extra: Any) -> dict[str, Any]:
    return {"payment_method": method, "account_id": account_id, **extra}


async def test_starts_empty(api: httpx.AsyncClient, as_user: Headers) -> None:
    r = await api.get(URL, headers=as_user())
    assert r.status_code == 200
    assert r.json() == {"defaults": []}


async def test_set_all_three_defaults(api: httpx.AsyncClient, as_user: Headers) -> None:
    h = as_user()
    ids = await three_accounts(api, h)
    r = await api.put(
        URL,
        headers=h,
        json={
            "defaults": [
                item("UPI", ids["bank"]),
                item("CARD", ids["card"]),
                item("CASH", ids["cash"]),
            ]
        },
    )
    assert r.status_code == 200
    by_method = {d["payment_method"]: d["account_id"] for d in r.json()["defaults"]}
    assert by_method == {"UPI": ids["bank"], "CARD": ids["card"], "CASH": ids["cash"]}
    assert (await api.get(URL, headers=h)).json() == r.json()


async def test_client_may_choose_the_id_of_a_new_default(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    h = as_user()
    ids = await three_accounts(api, h)
    chosen = new_id()
    r = await api.put(URL, headers=h, json={"defaults": [item("UPI", ids["bank"], id=chosen)]})
    assert r.json()["defaults"][0]["id"] == chosen


@pytest.mark.parametrize(
    ("method", "wrong_key"),
    [("UPI", "cash"), ("UPI", "card"), ("CARD", "bank"), ("CASH", "bank")],
)
async def test_account_type_must_suit_the_method(
    api: httpx.AsyncClient, as_user: Headers, method: str, wrong_key: str
) -> None:
    h = as_user()
    ids = await three_accounts(api, h)
    r = await api.put(URL, headers=h, json={"defaults": [item(method, ids[wrong_key])]})
    assert r.status_code == 422
    assert r.json()["code"] == "PAYMENT_DEFAULT_TYPE_MISMATCH"
    assert (await api.get(URL, headers=h)).json() == {"defaults": []}


async def test_unknown_account_is_rejected(api: httpx.AsyncClient, as_user: Headers) -> None:
    r = await api.put(URL, headers=as_user(), json={"defaults": [item("UPI", new_id())]})
    assert r.status_code == 422
    assert r.json()["code"] == "ACCOUNT_NOT_FOUND"


async def test_archived_accounts_cannot_become_defaults(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    h = as_user()
    ids = await three_accounts(api, h)
    await api.post(f"/api/v1/accounts/{ids['bank']}/archive", headers=h)
    r = await api.put(URL, headers=h, json={"defaults": [item("UPI", ids["bank"])]})
    assert r.status_code == 422
    assert r.json()["code"] == "ACCOUNT_ARCHIVED"


async def test_changing_a_default_keeps_the_row_and_bumps_its_version(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    h = as_user()
    ids = await three_accounts(api, h)
    second_bank = await make_account(api, h, "ICICI", "BANK")
    first = (await api.put(URL, headers=h, json={"defaults": [item("UPI", ids["bank"])]})).json()
    second = (await api.put(URL, headers=h, json={"defaults": [item("UPI", second_bank)]})).json()
    assert second["defaults"][0]["id"] == first["defaults"][0]["id"]
    assert second["defaults"][0]["account_id"] == second_bank
    assert second["defaults"][0]["version"] == 2


async def test_replay_does_not_bump_the_version(api: httpx.AsyncClient, as_user: Headers) -> None:
    h = as_user()
    ids = await three_accounts(api, h)
    body = {"defaults": [item("UPI", ids["bank"])]}
    first = (await api.put(URL, headers=h, json=body)).json()
    again = (await api.put(URL, headers=h, json=body)).json()
    assert again == first


async def test_partial_update_leaves_other_methods_alone(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    h = as_user()
    ids = await three_accounts(api, h)
    await api.put(
        URL, headers=h, json={"defaults": [item("UPI", ids["bank"]), item("CASH", ids["cash"])]}
    )
    other_bank = await make_account(api, h, "ICICI", "BANK")
    r = await api.put(URL, headers=h, json={"defaults": [item("UPI", other_bank)]})
    by_method = {d["payment_method"]: d["account_id"] for d in r.json()["defaults"]}
    assert by_method == {"UPI": other_bank, "CASH": ids["cash"]}


@pytest.mark.parametrize(
    "body",
    [
        {"defaults": []},
        {"defaults": [{"payment_method": "UPI"}]},
        {
            "defaults": [
                {"payment_method": "NEFT", "account_id": "00000000-0000-0000-0000-000000000001"}
            ]
        },
        {},
    ],
)
async def test_invalid_bodies(
    api: httpx.AsyncClient, as_user: Headers, body: dict[str, Any]
) -> None:
    r = await api.put(URL, headers=as_user(), json=body)
    assert r.status_code == 422


async def test_each_method_may_appear_once(api: httpx.AsyncClient, as_user: Headers) -> None:
    h = as_user()
    ids = await three_accounts(api, h)
    other = await make_account(api, h, "ICICI", "BANK")
    r = await api.put(
        URL, headers=h, json={"defaults": [item("UPI", ids["bank"]), item("UPI", other)]}
    )
    assert r.status_code == 422


async def test_a_default_account_cannot_be_archived(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    h = as_user()
    ids = await three_accounts(api, h)
    await api.put(URL, headers=h, json={"defaults": [item("UPI", ids["bank"])]})
    r = await api.post(f"/api/v1/accounts/{ids['bank']}/archive", headers=h)
    assert r.status_code == 409
    assert r.json()["code"] == "ACCOUNT_IS_PAYMENT_DEFAULT"
    assert r.json()["methods"] == ["UPI"]
    patched = await api.patch(
        f"/api/v1/accounts/{ids['bank']}", headers=h, json={"is_archived": True}
    )
    assert patched.status_code == 409


async def test_archiving_works_once_the_default_moves(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    h = as_user()
    ids = await three_accounts(api, h)
    other = await make_account(api, h, "ICICI", "BANK")
    await api.put(URL, headers=h, json={"defaults": [item("UPI", ids["bank"])]})
    await api.put(URL, headers=h, json={"defaults": [item("UPI", other)]})
    assert (await api.post(f"/api/v1/accounts/{ids['bank']}/archive", headers=h)).status_code == 200


async def test_changing_a_default_account_to_an_unsuitable_type_is_refused(
    api: httpx.AsyncClient, as_user: Headers
) -> None:
    h = as_user()
    ids = await three_accounts(api, h)
    await api.put(URL, headers=h, json={"defaults": [item("UPI", ids["bank"])]})
    r = await api.patch(f"/api/v1/accounts/{ids['bank']}", headers=h, json={"type": "OTHER"})
    assert r.status_code == 409
    assert r.json()["code"] == "ACCOUNT_TYPE_IN_USE"
    ok = await api.patch(f"/api/v1/accounts/{ids['bank']}", headers=h, json={"type": "BANK"})
    assert ok.status_code == 200


async def test_defaults_are_per_user(api: httpx.AsyncClient, as_user: Headers) -> None:
    ids = await three_accounts(api, as_user("alice"))
    await api.put(URL, headers=as_user("alice"), json={"defaults": [item("UPI", ids["bank"])]})
    assert (await api.get(URL, headers=as_user("bob"))).json() == {"defaults": []}
