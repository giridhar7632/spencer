"""User A must never read or change user B's data, through any route.

`CASES` must cover every authenticated route the app registers; `test_every_route_has_a_case`
fails when a new route is added without one, so this file grows with each task.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import asyncpg
import httpx
import pytest
from fastapi import FastAPI

from tests.helpers import account, category, new_id

pytestmark = pytest.mark.integration

Headers = Callable[[str], dict[str, str]]
PUBLIC_ROUTES = {("GET", "/api/v1/health/live"), ("GET", "/api/v1/health/ready")}
# Routes that only ever act on the caller's own data (no id from the client).
SELF_ROUTES = {
    ("GET", "/api/v1/me"),
    ("PATCH", "/api/v1/me"),
    # Sync reads and writes only the caller's rows; tests/sync covers pushing another user's id.
    ("POST", "/api/v1/sync/push"),
    ("GET", "/api/v1/sync/pull"),
    # Voice reads only the caller's categories, defaults and recent rows; it writes nothing.
    ("POST", "/api/v1/voice/extract"),
    # Export and deletion act on the caller only; tests/api/test_privacy.py checks both.
    ("GET", "/api/v1/me/export"),
    ("DELETE", "/api/v1/me"),
}


@dataclass(frozen=True)
class Victim:
    """Records owned by bob that alice will try to reach."""

    account: str
    category: str
    trip: str
    income_source: str
    transaction: str
    import_batch: str
    rule: str


async def make_victim(api: httpx.AsyncClient, bob: dict[str, str]) -> Victim:
    acct = (await api.put(f"/api/v1/accounts/{new_id()}", headers=bob, json=account())).json()
    cat = (await api.put(f"/api/v1/categories/{new_id()}", headers=bob, json=category())).json()
    trip = (await api.put(f"/api/v1/trips/{new_id()}", headers=bob, json={"name": "Goa"})).json()
    src = (
        await api.put(f"/api/v1/income-sources/{new_id()}", headers=bob, json={"name": "Salary"})
    ).json()
    await api.put(
        "/api/v1/settings/payment-defaults",
        headers=bob,
        json={"defaults": [{"payment_method": "UPI", "account_id": acct["id"]}]},
    )
    tx = (
        await api.put(
            f"/api/v1/transactions/{new_id()}",
            headers=bob,
            json={
                "type": "EXPENSE",
                "amount_paise": 45_000,
                "occurred_on": "2026-08-17",
                "description": "bob lunch",
                "category_id": cat["id"],
                "payment_method": "UPI",
            },
        )
    ).json()
    csv = (
        'Date,Name,Category,Amount,Payment Method\n"August 3, 2025",bob secret,Food,₹450.00,UPI\n'
    ).encode()
    batch = (
        await api.post("/api/v1/imports", headers=bob, files={"file": ("b.csv", csv, "text/csv")})
    ).json()
    await api.put(
        f"/api/v1/imports/{batch['id']}/mapping",
        headers=bob,
        json={"mapping": batch["column_mapping"], "options": batch["options"]},
    )
    await api.post(f"/api/v1/imports/{batch['id']}/validate", headers=bob)
    rule = (
        await api.put(
            f"/api/v1/recurring/{new_id()}",
            headers=bob,
            json={
                "type": "EXPENSE",
                "amount_paise": 2_500_000,
                "description": "bob loan",
                "category_id": cat["id"],
                "payment_method": "UPI",
                "frequency": "MONTHLY",
                "day_of_month": 10,
                "start_on": "2026-08-01",
                "approval_mode": "REQUIRE_APPROVAL",
            },
        )
    ).json()
    return Victim(acct["id"], cat["id"], trip["id"], src["id"], tx["id"], batch["id"], rule["id"])


def expense_using(v: Victim, **kw: str) -> dict[str, Any]:
    """An expense body that points at bob's records (alice has none of her own)."""
    body = {
        "type": "EXPENSE",
        "amount_paise": 100,
        "occurred_on": "2026-08-17",
        "description": "x",
        "category_id": v.category,
        "from_account_id": v.account,
    }
    return body | kw


Attack = Callable[[httpx.AsyncClient, dict[str, str], Victim], Awaitable[httpx.Response]]


@dataclass(frozen=True)
class Case:
    method: str
    path: str
    attack: Attack
    # Status alice must get. 404 = "no such record" (we never confirm another user's id exists).
    expected: frozenset[int]
    # For list/collection routes: the response must not mention bob's ids.
    check_leak: bool = False


def case(method: str, path: str, attack: Attack, *expected: int, leak: bool = False) -> Case:
    return Case(method, path, attack, frozenset(expected), leak)


CASES: list[Case] = [
    # accounts
    case(
        "GET",
        "/api/v1/accounts",
        lambda c, h, v: c.get("/api/v1/accounts?include_archived=true", headers=h),
        200,
        leak=True,
    ),
    case(
        "GET",
        "/api/v1/accounts/{account_id}",
        lambda c, h, v: c.get(f"/api/v1/accounts/{v.account}", headers=h),
        404,
    ),
    case(
        "PATCH",
        "/api/v1/accounts/{account_id}",
        lambda c, h, v: c.patch(f"/api/v1/accounts/{v.account}", headers=h, json={"name": "pwned"}),
        404,
    ),
    case(
        "POST",
        "/api/v1/accounts/{account_id}/archive",
        lambda c, h, v: c.post(f"/api/v1/accounts/{v.account}/archive", headers=h),
        404,
    ),
    # PUT with someone else's id must not overwrite or reveal their row.
    case(
        "PUT",
        "/api/v1/accounts/{account_id}",
        lambda c, h, v: c.put(f"/api/v1/accounts/{v.account}", headers=h, json=account("pwned")),
        409,
    ),
    # payment defaults: cannot point a default at bob's account
    case(
        "GET",
        "/api/v1/settings/payment-defaults",
        lambda c, h, v: c.get("/api/v1/settings/payment-defaults", headers=h),
        200,
        leak=True,
    ),
    case(
        "PUT",
        "/api/v1/settings/payment-defaults",
        lambda c, h, v: c.put(
            "/api/v1/settings/payment-defaults",
            headers=h,
            json={"defaults": [{"payment_method": "UPI", "account_id": v.account}]},
        ),
        422,
    ),
    # categories
    case(
        "GET",
        "/api/v1/categories",
        lambda c, h, v: c.get("/api/v1/categories?include_inactive=true", headers=h),
        200,
        leak=True,
    ),
    case(
        "PATCH",
        "/api/v1/categories/{category_id}",
        lambda c, h, v: c.patch(
            f"/api/v1/categories/{v.category}", headers=h, json={"name": "pwned"}
        ),
        404,
    ),
    case(
        "DELETE",
        "/api/v1/categories/{category_id}",
        lambda c, h, v: c.delete(f"/api/v1/categories/{v.category}", headers=h),
        404,
    ),
    case(
        "PUT",
        "/api/v1/categories/{category_id}",
        lambda c, h, v: c.put(
            f"/api/v1/categories/{v.category}", headers=h, json=category("pwned")
        ),
        409,
    ),
    # trips
    case("GET", "/api/v1/trips", lambda c, h, v: c.get("/api/v1/trips", headers=h), 200, leak=True),
    case(
        "PATCH",
        "/api/v1/trips/{trip_id}",
        lambda c, h, v: c.patch(f"/api/v1/trips/{v.trip}", headers=h, json={"name": "pwned"}),
        404,
    ),
    case(
        "PUT",
        "/api/v1/trips/{trip_id}",
        lambda c, h, v: c.put(f"/api/v1/trips/{v.trip}", headers=h, json={"name": "pwned"}),
        409,
    ),
    # income sources (also: cannot use bob's account as a default)
    case(
        "GET",
        "/api/v1/income-sources",
        lambda c, h, v: c.get("/api/v1/income-sources?include_inactive=true", headers=h),
        200,
        leak=True,
    ),
    case(
        "GET",
        "/api/v1/income-sources/{source_id}",
        lambda c, h, v: c.get(f"/api/v1/income-sources/{v.income_source}", headers=h),
        404,
    ),
    case(
        "PATCH",
        "/api/v1/income-sources/{source_id}",
        lambda c, h, v: c.patch(
            f"/api/v1/income-sources/{v.income_source}", headers=h, json={"name": "pwned"}
        ),
        404,
    ),
    case(
        "PUT",
        "/api/v1/income-sources/{source_id}",
        lambda c, h, v: c.put(
            f"/api/v1/income-sources/{new_id()}",
            headers=h,
            json={"name": "Mine", "default_account_id": v.account},
        ),
        422,
    ),
]

LEDGER = "/api/v1/transactions"
CASES += [
    case("GET", LEDGER, lambda c, h, v: c.get(LEDGER, headers=h), 200, leak=True),
    case(
        "GET",
        LEDGER + "/{transaction_id}",
        lambda c, h, v: c.get(f"{LEDGER}/{v.transaction}", headers=h),
        404,
    ),
    case(
        "PATCH",
        LEDGER + "/{transaction_id}",
        lambda c, h, v: c.patch(f"{LEDGER}/{v.transaction}", headers=h, json={"amount_paise": 1}),
        404,
    ),
    case(
        "DELETE",
        LEDGER + "/{transaction_id}",
        lambda c, h, v: c.delete(f"{LEDGER}/{v.transaction}", headers=h),
        404,
    ),
    # A new transaction that points at bob's account and category must be refused.
    case(
        "PUT",
        LEDGER + "/{transaction_id}",
        lambda c, h, v: c.put(f"{LEDGER}/{new_id()}", headers=h, json=expense_using(v)),
        422,
    ),
    case(
        "PUT",
        LEDGER + "/{transaction_id}/refunds/{refund_id}",
        lambda c, h, v: c.put(
            f"{LEDGER}/{v.transaction}/refunds/{new_id()}",
            headers=h,
            json={"amount_paise": 1, "occurred_on": "2026-08-18", "to_account_id": v.account},
        ),
        422,
    ),
    case(
        "PUT",
        "/api/v1/transfers/{transaction_id}",
        lambda c, h, v: c.put(
            f"/api/v1/transfers/{new_id()}",
            headers=h,
            json={
                "from_account_id": v.account,
                "to_account_id": new_id(),
                "amount_paise": 1,
                "occurred_on": "2026-08-18",
            },
        ),
        422,
    ),
    case(
        "PUT",
        "/api/v1/income/{transaction_id}",
        lambda c, h, v: c.put(
            f"/api/v1/income/{new_id()}",
            headers=h,
            json={"to_account_id": v.account, "amount_paise": 1, "occurred_on": "2026-08-18"},
        ),
        422,
    ),
    case(
        "PUT",
        "/api/v1/investments/{transaction_id}",
        lambda c, h, v: c.put(
            f"/api/v1/investments/{new_id()}",
            headers=h,
            json={
                "from_account_id": v.account,
                "to_account_id": v.account,
                "amount_paise": 1,
                "occurred_on": "2026-08-18",
            },
        ),
        422,
    ),
    case(
        "GET",
        "/api/v1/accounts/balances",
        lambda c, h, v: c.get("/api/v1/accounts/balances", headers=h),
        200,
        leak=True,
    ),
]


RULES = "/api/v1/recurring"
CASES += [
    case("GET", RULES, lambda c, h, v: c.get(RULES, headers=h), 200, leak=True),
    case(
        "DELETE",
        RULES + "/{rule_id}",
        lambda c, h, v: c.delete(f"{RULES}/{v.rule}", headers=h),
        404,
    ),
    case(
        "POST",
        RULES + "/{rule_id}/pause",
        lambda c, h, v: c.post(f"{RULES}/{v.rule}/pause", headers=h),
        404,
    ),
    case(
        "POST",
        RULES + "/{rule_id}/resume",
        lambda c, h, v: c.post(f"{RULES}/{v.rule}/resume", headers=h),
        404,
    ),
    case(
        "GET",
        RULES + "/{rule_id}/preview",
        lambda c, h, v: c.get(f"{RULES}/{v.rule}/preview", headers=h),
        404,
    ),
    # Overwriting bob's rule id, or a new rule paid from bob's account, must be refused.
    case(
        "PUT",
        RULES + "/{rule_id}",
        lambda c, h, v: c.put(
            f"{RULES}/{v.rule}",
            headers=h,
            json={
                "type": "INCOME",
                "amount_paise": 1,
                "description": "x",
                "to_account_id": v.account,
                "frequency": "DAILY",
                "start_on": "2026-08-01",
            },
        ),
        409,
        422,
    ),
    case(
        "POST",
        LEDGER + "/{transaction_id}/approve",
        lambda c, h, v: c.post(f"{LEDGER}/{v.transaction}/approve", headers=h),
        404,
    ),
    case(
        "POST",
        LEDGER + "/{transaction_id}/skip",
        lambda c, h, v: c.post(f"{LEDGER}/{v.transaction}/skip", headers=h),
        404,
    ),
]


# Analytics and reports take no record ids: alice must simply see none of bob's money. Bob's
# lunch (₹450 = 45000 paise) is in August 2026, so any leak would show up as 45000.
def no_bob_money(path: str) -> Attack:
    return lambda c, h, v: c.get(path, headers=h)


READ_ONLY = [
    ("/api/v1/analytics/summary", "?month=2026-08"),
    ("/api/v1/analytics/categories", "?from=2026-08-01&to=2026-08-31"),
    ("/api/v1/analytics/payment-methods", "?month=2026-08"),
    ("/api/v1/analytics/accounts", "?month=2026-08"),
    ("/api/v1/analytics/trends", "?months=3&until=2026-08"),
    ("/api/v1/analytics/cash", "?month=2026-08"),
    ("/api/v1/analytics/credit-cards", "?month=2026-08"),
    ("/api/v1/analytics/compare", "?month=2026-08"),
    ("/api/v1/reports/monthly", "?limit=3"),
]
CASES += [
    case("GET", path, no_bob_money(path + query), 200, leak=True) for path, query in READ_ONLY
]
CASES += [
    case(
        "GET",
        "/api/v1/reports/monthly/{month}",
        no_bob_money("/api/v1/reports/monthly/2026-08"),
        200,
        leak=True,
    )
]

IMPORTS = "/api/v1/imports"
ALICE_CSV = b'Date,Name,Amount\n"August 3, 2025",tea,20\n'
CASES += [
    case("GET", IMPORTS, lambda c, h, v: c.get(IMPORTS, headers=h), 200, leak=True),
    # Uploading only ever creates the caller's own batch.
    case(
        "POST",
        IMPORTS,
        lambda c, h, v: c.post(
            IMPORTS, headers=h, files={"file": ("a.csv", ALICE_CSV, "text/csv")}
        ),
        201,
    ),
    case(
        "GET",
        IMPORTS + "/{batch_id}",
        lambda c, h, v: c.get(f"{IMPORTS}/{v.import_batch}", headers=h),
        404,
    ),
    case(
        "PUT",
        IMPORTS + "/{batch_id}/mapping",
        lambda c, h, v: c.put(
            f"{IMPORTS}/{v.import_batch}/mapping",
            headers=h,
            json={
                "mapping": {"occurred_on": "Date", "description": "Name", "amount": "Amount"},
                "options": {},
            },
        ),
        404,
    ),
    case(
        "POST",
        IMPORTS + "/{batch_id}/validate",
        lambda c, h, v: c.post(f"{IMPORTS}/{v.import_batch}/validate", headers=h),
        404,
    ),
    case(
        "GET",
        IMPORTS + "/{batch_id}/rows",
        lambda c, h, v: c.get(f"{IMPORTS}/{v.import_batch}/rows", headers=h),
        404,
    ),
    case(
        "PATCH",
        IMPORTS + "/{batch_id}/rows/{row_number}",
        lambda c, h, v: c.patch(
            f"{IMPORTS}/{v.import_batch}/rows/1", headers=h, json={"included": False}
        ),
        404,
    ),
    case(
        "POST",
        IMPORTS + "/{batch_id}/commit",
        lambda c, h, v: c.post(f"{IMPORTS}/{v.import_batch}/commit", headers=h),
        404,
    ),
    case(
        "POST",
        IMPORTS + "/{batch_id}/rollback",
        lambda c, h, v: c.post(f"{IMPORTS}/{v.import_batch}/rollback", headers=h),
        404,
    ),
    case(
        "GET",
        IMPORTS + "/{batch_id}/export",
        lambda c, h, v: c.get(f"{IMPORTS}/{v.import_batch}/export", headers=h),
        404,
    ),
]

EXTRA_CASES: list[Case] = [
    # Reusing bob's transaction id for alice's own write collides instead of overwriting.
    case(
        "PUT",
        LEDGER + "/{transaction_id}",
        lambda c, h, v: c.put(f"{LEDGER}/{v.transaction}", headers=h, json=expense_using(v)),
        409,
        422,
    ),
    # Pointing only the category at bob's (account omitted: no defaults) is refused too.
    case(
        "PUT",
        LEDGER + "/{transaction_id}",
        lambda c, h, v: c.put(
            f"{LEDGER}/{new_id()}", headers=h, json=expense_using(v, from_account_id=new_id())
        ),
        422,
    ),
    # The id-collision case for income sources (the main PUT case above tests the FK instead).
    case(
        "PUT",
        "/api/v1/income-sources/{source_id}",
        lambda c, h, v: c.put(
            f"/api/v1/income-sources/{v.income_source}", headers=h, json={"name": "pwned"}
        ),
        409,
    ),
]


def registered_routes(app: FastAPI) -> set[tuple[str, str]]:
    """Every (METHOD, full path) the app serves, read from its OpenAPI schema.

    `app.routes` is not usable here: this FastAPI version nests included routers.
    """
    methods = {"get", "put", "post", "patch", "delete"}
    return {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        for method in operations
        if method in methods
    }


async def test_every_route_has_a_case(api_app: FastAPI) -> None:
    routes = registered_routes(api_app)
    assert len(routes) > 20, "route discovery broke; the guard would pass vacuously"
    covered = {(c.method, c.path) for c in CASES} | PUBLIC_ROUTES | SELF_ROUTES
    uncovered = routes - covered
    assert uncovered == set(), f"add isolation cases for: {sorted(uncovered)}"
    stale = covered - routes
    assert stale == set(), f"cases for routes that no longer exist: {sorted(stale)}"


@pytest.mark.parametrize("attack", CASES + EXTRA_CASES, ids=lambda c: f"{c.method} {c.path}")
async def test_alice_cannot_reach_bobs_data(
    api: httpx.AsyncClient, as_user: Headers, admin_conn: asyncpg.Connection, attack: Case
) -> None:
    victim = await make_victim(api, as_user("bob"))
    await api.get("/api/v1/me", headers=as_user("alice"))
    before = await snapshot(admin_conn)

    r = await attack.attack(api, as_user("alice"), victim)

    assert r.status_code in attack.expected, r.text
    if attack.check_leak:
        for bob_id in vars(victim).values():
            assert bob_id not in r.text
        assert "45000" not in r.text and "₹450" not in r.text, "bob's spending leaked"
    if r.status_code >= 400:
        assert bob_names_absent(r.text)
    assert await snapshot(admin_conn) == before, "bob's rows changed"


def bob_names_absent(text: str) -> bool:
    # Error bodies must not echo bob's record contents.
    names = ("HDFC Savings", "Goa", "Salary", "bob lunch", "bob secret", "bob loan")
    return all(name not in text for name in names)


async def snapshot(conn: asyncpg.Connection) -> list[tuple[Any, ...]]:
    """Every row bob owns, with version, so any change at all is detected."""
    rows: list[tuple[Any, ...]] = []
    for table in (
        "accounts",
        "categories",
        "trips",
        "income_sources",
        "payment_method_defaults",
        "transactions",
        "recurring_transactions",
    ):
        rows += [
            (table, *r.values())
            for r in await conn.fetch(
                # table names come from the literal tuple above
                f"SELECT t.id, t.version, t.deleted_at FROM app.{table} t "  # noqa: S608
                "JOIN app.users u ON u.id = t.user_id "
                "WHERE u.auth_subject = 'sub-bob' ORDER BY t.id"
            )
        ]
    rows += [
        ("import_batches", *r.values())
        for r in await conn.fetch(
            "SELECT b.id, b.status, b.updated_at FROM app.import_batches b "
            "JOIN app.users u ON u.id = b.user_id WHERE u.auth_subject = 'sub-bob' ORDER BY 1"
        )
    ]
    rows += [
        ("import_rows", *r.values())
        for r in await conn.fetch(
            "SELECT r.batch_id, r.row_number, r.status, r.included, r.transaction_id "
            "FROM app.import_rows r JOIN app.users u ON u.id = r.user_id "
            "WHERE u.auth_subject = 'sub-bob' ORDER BY 1, 2"
        )
    ]
    return rows
