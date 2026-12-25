from typing import Any

import asyncpg
import pytest

from tests.helpers import new_id
from tests.ledger_setup import API, Ledger

pytestmark = pytest.mark.integration


def expense_body(ledger: Ledger, **kw: Any) -> dict[str, Any]:
    body = {
        "type": "EXPENSE",
        "amount_paise": 45_000,
        "occurred_on": "2026-08-17",
        "description": "lunch",
        "category_id": ledger.food,
        "payment_method": "UPI",
    }
    return body | kw


# ---- create / replace ------------------------------------------------------------------------


async def test_create_returns_201_with_inferred_account(ledger: Ledger) -> None:
    r = await ledger.put(expense_body(ledger, notes="with team"))
    assert r.status_code == 201
    body = r.json()
    assert body["from_account_id"] == ledger.bank
    assert body["to_account_id"] is None
    assert (body["status"], body["source"], body["currency"], body["version"]) == (
        "POSTED",
        "MANUAL",
        "INR",
        1,
    )
    assert body["notes"] == "with team"


@pytest.mark.parametrize(("method", "attr"), [("UPI", "bank"), ("CARD", "card"), ("CASH", "cash")])
async def test_each_payment_method_maps_to_its_default(
    ledger: Ledger, method: str, attr: str
) -> None:
    tx = await ledger.ok(expense_body(ledger, payment_method=method))
    assert tx["from_account_id"] == getattr(ledger, attr)


async def test_explicit_account_overrides_the_default(ledger: Ledger) -> None:
    tx = await ledger.ok(expense_body(ledger, payment_method="UPI", from_account_id=ledger.cash))
    assert tx["from_account_id"] == ledger.cash


async def test_missing_default_is_a_clear_error(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    await admin_conn.execute("DELETE FROM app.payment_method_defaults WHERE payment_method='CASH'")
    r = await ledger.put(expense_body(ledger, payment_method="CASH"))
    assert (r.status_code, r.json()["code"], r.json()["payment_method"]) == (
        422,
        "PAYMENT_DEFAULT_MISSING",
        "CASH",
    )


async def test_expense_with_neither_method_nor_account_is_rejected(ledger: Ledger) -> None:
    r = await ledger.put(expense_body(ledger, payment_method=None))
    assert (r.status_code, r.json()["code"], r.json()["field"]) == (
        422,
        "LEDGER_INVALID_SHAPE",
        "from_account_id",
    )


async def test_put_replay_is_idempotent(ledger: Ledger, admin_conn: asyncpg.Connection) -> None:
    tx_id = new_id()
    first = await ledger.put(expense_body(ledger), tx_id)
    seq = await admin_conn.fetchval("SELECT last_seq FROM app.user_sync_state")
    again = await ledger.put(expense_body(ledger), tx_id)
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json()
    assert await admin_conn.fetchval("SELECT last_seq FROM app.user_sync_state") == seq
    assert await admin_conn.fetchval("SELECT count(*) FROM app.transactions") == 1


async def test_put_with_changes_replaces_and_bumps_version(ledger: Ledger) -> None:
    tx_id = new_id()
    await ledger.put(expense_body(ledger), tx_id)
    r = await ledger.put(expense_body(ledger, amount_paise=50_000, payment_method="CARD"), tx_id)
    assert (r.status_code, r.json()["amount_paise"], r.json()["version"]) == (200, 50_000, 2)
    assert r.json()["from_account_id"] == ledger.card


async def test_source_is_set_on_creation_only(ledger: Ledger) -> None:
    tx_id = new_id()
    first = await ledger.put(expense_body(ledger, source="VOICE"), tx_id)
    edited = await ledger.put(expense_body(ledger, amount_paise=1, source="MANUAL"), tx_id)
    assert first.json()["source"] == edited.json()["source"] == "VOICE"


@pytest.mark.parametrize("source", ["RECURRING", "NOTION_IMPORT", "SYSTEM"])
async def test_clients_cannot_claim_server_sources(ledger: Ledger, source: str) -> None:
    r = await ledger.put(expense_body(ledger, source=source))
    assert r.status_code == 422


@pytest.mark.parametrize(
    "override",
    [
        {"amount_paise": 0},
        {"amount_paise": -100},
        {"amount_paise": 450.5},
        {"amount_paise": "45000"},
        {"amount_paise": 100_000_000_001},
        {"description": ""},
        {"description": "   "},
        {"description": "d" * 201},
        {"notes": "n" * 2001},
        {"occurred_on": "2026-02-30"},
        {"occurred_on": "1989-12-31"},
        {"occurred_on": "2101-01-01"},
        {"occurred_at": "2026-08-17T12:00:00"},  # naive datetimes are ambiguous
        {"type": "GIFT"},
        {"payment_method": "NEFT"},
        {"currency": "USD"},
        {"status": "PENDING_APPROVAL"},
        {"user_id": "00000000-0000-0000-0000-000000000000"},
        {"version": 7},
    ],
)
async def test_invalid_bodies_are_422(ledger: Ledger, override: dict[str, Any]) -> None:
    r = await ledger.put(expense_body(ledger) | override)
    assert (r.status_code, r.json()["code"]) == (422, "VALIDATION_ERROR")


async def test_aware_occurred_at_is_accepted(ledger: Ledger) -> None:
    tx = await ledger.ok(expense_body(ledger, occurred_at="2026-08-17T13:05:00+05:30"))
    assert tx["occurred_at"] == "2026-08-17T07:35:00Z"


async def test_category_must_exist_and_suit_the_type(ledger: Ledger) -> None:
    unknown = await ledger.put(expense_body(ledger, category_id=new_id()))
    wrong_kind = await ledger.put(expense_body(ledger, category_id=ledger.sip))
    assert (unknown.status_code, unknown.json()["code"]) == (422, "CATEGORY_NOT_FOUND")
    assert (wrong_kind.status_code, wrong_kind.json()["code"]) == (422, "CATEGORY_KIND_MISMATCH")


async def test_inactive_categories_are_still_accepted(ledger: Ledger) -> None:
    await ledger.api.patch(
        f"{API}/categories/{ledger.food}", headers=ledger.headers, json={"is_active": False}
    )
    assert (await ledger.put(expense_body(ledger))).status_code == 201


async def test_a_category_in_use_cannot_be_deleted(ledger: Ledger) -> None:
    await ledger.ok(expense_body(ledger))
    r = await ledger.api.delete(f"{API}/categories/{ledger.food}", headers=ledger.headers)
    assert (r.status_code, r.json()["code"]) == (409, "CATEGORY_IN_USE")


async def test_trip_and_income_source_references_are_checked(ledger: Ledger) -> None:
    trip = await ledger.api.put(
        f"{API}/trips/{new_id()}", headers=ledger.headers, json={"name": "Mysore"}
    )
    ok = await ledger.put(expense_body(ledger, trip_id=trip.json()["id"]))
    bad_trip = await ledger.put(expense_body(ledger, trip_id=new_id()))
    assert ok.json()["trip_id"] == trip.json()["id"]
    assert bad_trip.json()["code"] == "TRIP_NOT_FOUND"
    bad_source = await ledger.api.put(
        f"{API}/income/{new_id()}",
        headers=ledger.headers,
        json={
            "income_source_id": new_id(),
            "payment_method": "UPI",
            "amount_paise": 1,
            "occurred_on": "2026-08-01",
        },
    )
    assert bad_source.json()["code"] == "INCOME_SOURCE_NOT_FOUND"


async def test_archived_accounts_cannot_be_chosen_for_new_transactions(ledger: Ledger) -> None:
    other = await ledger.api.put(
        f"{API}/accounts/{new_id()}", headers=ledger.headers, json={"name": "Old", "type": "BANK"}
    )
    await ledger.api.post(f"{API}/accounts/{other.json()['id']}/archive", headers=ledger.headers)
    r = await ledger.put(expense_body(ledger, from_account_id=other.json()["id"]))
    assert (r.status_code, r.json()["code"]) == (422, "ACCOUNT_ARCHIVED")


async def test_old_transactions_on_an_archived_account_stay_editable(ledger: Ledger) -> None:
    other = (
        await ledger.api.put(
            f"{API}/accounts/{new_id()}",
            headers=ledger.headers,
            json={"name": "Old", "type": "BANK"},
        )
    ).json()
    tx = await ledger.ok(expense_body(ledger, from_account_id=other["id"]))
    await ledger.api.post(f"{API}/accounts/{other['id']}/archive", headers=ledger.headers)
    r = await ledger.api.patch(
        f"{API}/transactions/{tx['id']}", headers=ledger.headers, json={"description": "fixed typo"}
    )
    assert r.status_code == 200


# ---- patch / delete --------------------------------------------------------------------------


async def test_changing_the_payment_method_switches_the_account(ledger: Ledger) -> None:
    """Plan demo (Task 8): edit a UPI expense to Card and the account follows."""
    tx = await ledger.ok(expense_body(ledger))
    r = await ledger.api.patch(
        f"{API}/transactions/{tx['id']}", headers=ledger.headers, json={"payment_method": "CARD"}
    )
    assert (r.json()["payment_method"], r.json()["from_account_id"]) == ("CARD", ledger.card)


async def test_patch_with_method_and_account_keeps_the_explicit_account(ledger: Ledger) -> None:
    tx = await ledger.ok(expense_body(ledger))
    r = await ledger.api.patch(
        f"{API}/transactions/{tx['id']}",
        headers=ledger.headers,
        json={"payment_method": "CARD", "from_account_id": ledger.cash},
    )
    assert r.json()["from_account_id"] == ledger.cash


async def test_patch_other_fields_keeps_the_account(ledger: Ledger) -> None:
    tx = await ledger.ok(expense_body(ledger, from_account_id=ledger.cash))
    r = await ledger.api.patch(
        f"{API}/transactions/{tx['id']}", headers=ledger.headers, json={"amount_paise": 1}
    )
    assert (r.json()["from_account_id"], r.json()["version"]) == (ledger.cash, 2)


async def test_patch_noop_and_validation(ledger: Ledger) -> None:
    tx = await ledger.ok(expense_body(ledger))
    url = f"{API}/transactions/{tx['id']}"
    same = await ledger.api.patch(url, headers=ledger.headers, json={"amount_paise": 45_000})
    assert same.json()["version"] == 1
    for bad in ({"amount_paise": None}, {"type": None}, {"description": None}, {"source": "VOICE"}):
        assert (await ledger.api.patch(url, headers=ledger.headers, json=bad)).status_code == 422
    shape = await ledger.api.patch(url, headers=ledger.headers, json={"category_id": None})
    assert (shape.status_code, shape.json()["code"]) == (422, "LEDGER_INVALID_SHAPE")


async def test_patch_can_retype_an_expense_into_a_transfer(ledger: Ledger) -> None:
    tx = await ledger.ok(expense_body(ledger))
    r = await ledger.api.patch(
        f"{API}/transactions/{tx['id']}",
        headers=ledger.headers,
        json={"type": "TRANSFER", "category_id": None, "to_account_id": ledger.cash},
    )
    assert r.status_code == 200, r.text
    assert (r.json()["type"], r.json()["from_account_id"]) == ("TRANSFER", ledger.bank)


async def test_unknown_ids_are_404(ledger: Ledger) -> None:
    url = f"{API}/transactions/{new_id()}"
    assert (await ledger.api.get(url, headers=ledger.headers)).status_code == 404
    assert (
        await ledger.api.patch(url, headers=ledger.headers, json={"amount_paise": 1})
    ).status_code == 404
    assert (await ledger.api.delete(url, headers=ledger.headers)).status_code == 404


async def test_delete_is_a_tombstone_and_put_restores(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    tx_id = new_id()
    await ledger.put(expense_body(ledger), tx_id)
    await ledger.api.delete(f"{API}/transactions/{tx_id}", headers=ledger.headers)
    row = await admin_conn.fetchrow("SELECT deleted_at, version FROM app.transactions")
    assert row["deleted_at"] is not None
    assert row["version"] == 2
    restored = await ledger.put(expense_body(ledger), tx_id)
    assert (restored.status_code, restored.json()["version"]) == (200, 3)


# ---- list ------------------------------------------------------------------------------------


async def test_list_is_newest_first_and_paginates_without_gaps(ledger: Ledger) -> None:
    created = []
    for day in (1, 3, 3, 3, 2, 5, 4):
        created.append(await ledger.ok(expense_body(ledger, occurred_on=f"2026-08-0{day}")))
    seen: list[dict[str, Any]] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 3} | ({"cursor": cursor} if cursor else {})
        page = (
            await ledger.api.get(f"{API}/transactions", headers=ledger.headers, params=params)
        ).json()
        seen += page["items"]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == 7
    assert len({t["id"] for t in seen}) == 7
    keys = [(t["occurred_on"], t["id"]) for t in seen]
    assert keys == sorted(keys, reverse=True)


async def test_list_filters(ledger: Ledger) -> None:
    trip = (
        await ledger.api.put(
            f"{API}/trips/{new_id()}", headers=ledger.headers, json={"name": "Goa"}
        )
    ).json()
    lunch = await ledger.ok(
        expense_body(ledger, description="Lunch 50% off", occurred_on="2026-08-01")
    )
    auto = await ledger.ok(
        expense_body(
            ledger,
            description="auto",
            category_id=ledger.transport,
            payment_method="CASH",
            occurred_on="2026-08-10",
            trip_id=trip["id"],
        )
    )
    atm = await ledger.transfer(ledger.bank, ledger.cash, 1_000, occurred_on="2026-08-20")

    async def ids(**params: str) -> set[str]:
        r = await ledger.api.get(f"{API}/transactions", headers=ledger.headers, params=params)
        assert r.status_code == 200, r.text
        return {t["id"] for t in r.json()["items"]}

    assert await ids(type="TRANSFER") == {atm["id"]}
    assert await ids(category_id=ledger.transport) == {auto["id"]}
    assert await ids(payment_method="CASH") == {auto["id"]}
    assert await ids(trip_id=trip["id"]) == {auto["id"]}
    assert await ids(account_id=ledger.cash) == {auto["id"], atm["id"]}  # either side
    assert await ids(**{"from": "2026-08-05", "to": "2026-08-15"}) == {auto["id"]}
    assert await ids(q="LUNCH") == {lunch["id"]}
    assert await ids(q="50%") == {lunch["id"]}
    assert await ids(q="%") == {lunch["id"]}  # wildcards are literal
    assert await ids(source="MANUAL") == {lunch["id"], auto["id"], atm["id"]}


@pytest.mark.parametrize(
    "params",
    [
        {"from": "2026-08-10", "to": "2026-08-01"},
        {"cursor": "not-base64!"},
        {"cursor": "WyJ4Il0"},
        {"limit": 0},
        {"limit": 201},
        {"type": "GIFT"},
        {"unknown": "1"},
        {"q": "x" * 101},
    ],
)
async def test_list_rejects_bad_parameters(ledger: Ledger, params: dict[str, Any]) -> None:
    r = await ledger.api.get(f"{API}/transactions", headers=ledger.headers, params=params)
    assert r.status_code == 422


async def test_list_hides_deleted(ledger: Ledger) -> None:
    tx = await ledger.ok(expense_body(ledger))
    await ledger.api.delete(f"{API}/transactions/{tx['id']}", headers=ledger.headers)
    page = (await ledger.api.get(f"{API}/transactions", headers=ledger.headers)).json()
    assert page == {"items": [], "next_cursor": None}


# ---- balances --------------------------------------------------------------------------------


async def test_balance_uses_the_opening_balance_window_and_as_of(ledger: Ledger) -> None:
    await ledger.api.patch(
        f"{API}/accounts/{ledger.bank}",
        headers=ledger.headers,
        json={"opening_balance_paise": 5_000_000, "opening_balance_on": "2026-08-10"},
    )
    await ledger.expense(100_000, occurred_on="2026-08-01")  # before opening: already in it
    await ledger.expense(20_000, occurred_on="2026-08-12")
    await ledger.expense(30_000, occurred_on="2026-08-20")
    assert (await ledger.balances())["bank"] == 4_950_000
    assert (await ledger.balances(as_of="2026-08-15"))["bank"] == 4_980_000
    response = await ledger.api.get(
        f"{API}/accounts/balances", headers=ledger.headers, params={"as_of": "2026-08-15"}
    )
    assert response.json()["as_of"] == "2026-08-15"


async def test_balances_include_archived_accounts(ledger: Ledger) -> None:
    other = (
        await ledger.api.put(
            f"{API}/accounts/{new_id()}",
            headers=ledger.headers,
            json={"name": "Old", "type": "BANK"},
        )
    ).json()
    await ledger.transfer(ledger.bank, other["id"], 700)
    await ledger.api.post(f"{API}/accounts/{other['id']}/archive", headers=ledger.headers)
    r = await ledger.api.get(f"{API}/accounts/balances", headers=ledger.headers)
    old = next(a for a in r.json()["accounts"] if a["account_id"] == other["id"])
    assert (old["is_archived"], old["balance_paise"]) == (True, 700)


async def test_balances_route_is_not_shadowed_by_account_ids(ledger: Ledger) -> None:
    r = await ledger.api.get(f"{API}/accounts/balances", headers=ledger.headers)
    assert r.status_code == 200
    assert {a["name"] for a in r.json()["accounts"]} >= {"HDFC Savings", "Axis Card"}
