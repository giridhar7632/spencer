"""Guarantees enforced by Postgres itself, with the service bypassed entirely."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import asyncpg
import pytest

pytestmark = pytest.mark.integration

MakeUser = Callable[[str], Awaitable[uuid.UUID]]


@dataclass
class Owner:
    user: uuid.UUID
    bank: uuid.UUID
    cash: uuid.UUID
    category: uuid.UUID


async def seed_owner(conn: asyncpg.Connection, user: uuid.UUID) -> Owner:
    bank, cash, category = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for account_id, name, kind in ((bank, "Bank", "BANK"), (cash, "Cash", "CASH")):
        await conn.execute(
            "INSERT INTO app.accounts (id, user_id, server_seq, client_updated_at, name, type)"
            " VALUES ($1, $2, 1, now(), $3, $4)",
            account_id,
            user,
            name,
            kind,
        )
    await conn.execute(
        "INSERT INTO app.categories (id, user_id, server_seq, client_updated_at, name, kind)"
        " VALUES ($1, $2, 1, now(), 'Food', 'EXPENSE')",
        category,
        user,
    )
    return Owner(user, bank, cash, category)


@pytest.fixture
async def owner(admin_conn: asyncpg.Connection, make_user: MakeUser) -> Owner:
    return await seed_owner(admin_conn, await make_user("owner"))


async def insert_tx(conn: asyncpg.Connection, o: Owner, **overrides: Any) -> uuid.UUID:
    row: dict[str, Any] = {
        "id": uuid.uuid4(),
        "user_id": o.user,
        "server_seq": 1,
        "type": "EXPENSE",
        "amount_paise": 100,
        "occurred_on": "2026-08-01",
        "description": "x",
        "source": "MANUAL",
        "from_account_id": o.bank,
        "category_id": o.category,
    }
    row.update(overrides)
    columns = [*row, "client_updated_at"]
    placeholders = [f"${i}" for i in range(1, len(row) + 1)]
    values = [date.fromisoformat(v) if k == "occurred_on" else v for k, v in row.items()]
    await conn.execute(
        f"INSERT INTO app.transactions ({', '.join(columns)}) "  # noqa: S608 - test-only literals
        f"VALUES ({', '.join(placeholders)}, now())",
        *values,
    )
    return uuid.UUID(str(row["id"]))


def accounts(o: Owner, frm: str | None, to: str | None) -> dict[str, Any]:
    pick = {"bank": o.bank, "cash": o.cash, None: None}
    return {"from_account_id": pick[frm], "to_account_id": pick[to]}


async def test_a_valid_row_is_accepted(admin_conn: asyncpg.Connection, owner: Owner) -> None:
    await insert_tx(admin_conn, owner)


@pytest.mark.parametrize(
    ("constraint", "overrides"),
    [
        ("amount_range", {"amount_paise": 0}),
        ("amount_range", {"amount_paise": -5}),
        ("amount_range", {"amount_paise": 100_000_000_001}),
        ("type_valid", {"type": "GIFT"}),
        ("source_valid", {"source": "SCRAPER"}),
        ("payment_method_valid", {"payment_method": "NEFT"}),
        ("description_length", {"description": ""}),
        ("expense_shape", {"from_account_id": None}),
        ("expense_shape", {"category_id": None}),
        ("expense_shape", {"to_account_id": "cash"}),
        ("income_shape", {"type": "INCOME", "category_id": None, "from_account_id": None}),
        ("transfer_shape", {"type": "TRANSFER", "category_id": None, "to_account_id": "bank"}),
        ("transfer_shape", {"type": "TRANSFER", "category_id": None}),
        ("transfer_shape", {"type": "TRANSFER", "to_account_id": "cash"}),
        ("investment_shape", {"type": "INVESTMENT", "to_account_id": "bank"}),
        ("refund_shape", {"type": "REFUND", "to_account_id": "cash"}),
        ("refund_of_only_refund", {"refund_of_transaction_id": "self"}),
        ("recurrence_pair", {"recurring_transaction_id": uuid.uuid4()}),
        ("import_pair", {"import_row_number": 3}),
    ],
)
async def test_check_constraints_reject_broken_ledgers(
    admin_conn: asyncpg.Connection, owner: Owner, constraint: str, overrides: dict[str, Any]
) -> None:
    pick = {"bank": owner.bank, "cash": owner.cash}
    resolved = {k: pick.get(v, v) if isinstance(v, str) else v for k, v in overrides.items()}
    if resolved.get("refund_of_transaction_id") == "self":
        resolved["id"] = resolved["refund_of_transaction_id"] = uuid.uuid4()
    with pytest.raises(asyncpg.CheckViolationError) as info:
        await insert_tx(admin_conn, owner, **resolved)
    assert info.value.constraint_name == f"ck_transactions_{constraint}"


async def test_imported_rows_may_lack_account_and_category(
    admin_conn: asyncpg.Connection, owner: Owner
) -> None:
    await insert_tx(
        admin_conn, owner, source="NOTION_IMPORT", from_account_id=None, category_id=None
    )


async def test_cannot_reference_another_users_account_or_category(
    admin_conn: asyncpg.Connection, owner: Owner, make_user: MakeUser
) -> None:
    other = await seed_owner(admin_conn, await make_user("other"))
    with pytest.raises(asyncpg.ForeignKeyViolationError) as account_info:
        await insert_tx(admin_conn, owner, from_account_id=other.bank)
    with pytest.raises(asyncpg.ForeignKeyViolationError) as category_info:
        await insert_tx(admin_conn, owner, category_id=other.category)
    assert account_info.value.constraint_name == "fk_transactions_from_account"
    assert category_info.value.constraint_name == "fk_transactions_category"


async def test_cannot_refund_another_users_transaction(
    admin_conn: asyncpg.Connection, owner: Owner, make_user: MakeUser
) -> None:
    other = await seed_owner(admin_conn, await make_user("other"))
    theirs = await insert_tx(admin_conn, other)
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await insert_tx(
            admin_conn,
            owner,
            type="REFUND",
            from_account_id=None,
            to_account_id=owner.bank,
            refund_of_transaction_id=theirs,
        )


async def test_one_transaction_per_recurring_occurrence(
    admin_conn: asyncpg.Connection, owner: Owner
) -> None:
    rule = uuid.uuid4()
    await admin_conn.execute(
        "INSERT INTO app.recurring_transactions (id, user_id, server_seq, client_updated_at, type,"
        " amount_paise, description, from_account_id, category_id, frequency, day_of_month,"
        " start_on, next_occurrence_on, approval_mode)"
        " VALUES ($1, $2, 1, now(), 'EXPENSE', 100, 'EMI', $3, $4, 'MONTHLY', 5,"
        " '2026-08-01', '2026-08-05', 'AUTO')",
        rule,
        owner.user,
        owner.bank,
        owner.category,
    )
    when = date(2026, 8, 5)
    await insert_tx(admin_conn, owner, recurring_transaction_id=rule, recurrence_occurrence_on=when)
    with pytest.raises(asyncpg.UniqueViolationError):
        await insert_tx(
            admin_conn, owner, recurring_transaction_id=rule, recurrence_occurrence_on=when
        )


async def test_an_occurrence_needs_its_rule(admin_conn: asyncpg.Connection, owner: Owner) -> None:
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await insert_tx(
            admin_conn,
            owner,
            recurring_transaction_id=uuid.uuid4(),
            recurrence_occurrence_on=date(2026, 8, 5),
        )


# ---- the ledger_entries view -----------------------------------------------------------------


@pytest.fixture
async def rw(app_rw_url: str) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(app_rw_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def test_view_posts_both_sides_and_skips_deleted_and_unposted(
    admin_conn: asyncpg.Connection, owner: Owner
) -> None:
    await insert_tx(
        admin_conn, owner, type="TRANSFER", category_id=None, **accounts(owner, "bank", "cash")
    )
    await insert_tx(admin_conn, owner, amount_paise=7, deleted_at=datetime.now(UTC))
    await insert_tx(admin_conn, owner, amount_paise=9, status="PENDING_APPROVAL")
    rows = await admin_conn.fetch(
        "SELECT account_id, delta_paise FROM app.ledger_entries ORDER BY delta_paise"
    )
    assert [(r["account_id"], r["delta_paise"]) for r in rows] == [
        (owner.bank, -100),
        (owner.cash, 100),
    ]


async def test_view_respects_row_level_security(
    admin_conn: asyncpg.Connection, owner: Owner, make_user: MakeUser, rw: asyncpg.Connection
) -> None:
    other = await seed_owner(admin_conn, await make_user("other"))
    await insert_tx(admin_conn, owner)
    await insert_tx(admin_conn, other)
    assert await rw.fetchval("SELECT count(*) FROM app.ledger_entries") == 0  # no user context
    async with rw.transaction():
        await rw.execute("SELECT set_config('app.user_id', $1, true)", str(owner.user))
        users = await rw.fetch("SELECT DISTINCT user_id FROM app.ledger_entries")
    assert [r["user_id"] for r in users] == [owner.user]


async def test_runtime_role_cannot_hard_delete_transactions(
    admin_conn: asyncpg.Connection, owner: Owner, rw: asyncpg.Connection
) -> None:
    await insert_tx(admin_conn, owner)
    async with rw.transaction():
        await rw.execute("SELECT set_config('app.user_id', $1, true)", str(owner.user))
        assert await rw.execute("DELETE FROM app.transactions") == "DELETE 0"
    assert await admin_conn.fetchval("SELECT count(*) FROM app.transactions") == 1
