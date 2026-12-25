import uuid

import asyncpg
import pytest

from app.modules.imports.csv_io import read_csv
from app.modules.imports.planner import (
    ImportOptions,
    ImportPlan,
    PlanContext,
    plan_import,
    suggest_mapping,
)
from app.modules.transactions.service import TransactionService
from tests.imports.helpers import (
    SAMPLE,
    committed,
    confirm,
    csv_of,
    line,
    post,
    upload,
    validated,
)
from tests.ledger_setup import API, Ledger

pytestmark = pytest.mark.integration


async def rows(ledger: Ledger, batch_id: str, **params: str) -> list[dict[str, object]]:
    r = await ledger.api.get(
        f"{API}/imports/{batch_id}/rows", headers=ledger.headers, params=params
    )
    return list(r.json()["items"])


async def test_bom_file_is_accepted(ledger: Ledger) -> None:
    batch = await validated(ledger, b"\xef\xbb\xbf" + SAMPLE.read_bytes())
    assert batch["headers"][0] == "Date"
    assert batch["preview"]["included"]["count"] == 19


async def test_blank_payment_method_is_imported_as_unknown(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    batch = await committed(ledger, csv_of(line(name="old rent", amount="₹5,000.00", method="")))
    assert batch["summary"]["by_payment_method"] == [
        {"payment_method": "UNKNOWN", "count": 1, "total_paise": 500_000}
    ]
    row = await admin_conn.fetchrow("SELECT payment_method, from_account_id FROM app.transactions")
    assert (row["payment_method"], row["from_account_id"]) == (None, None)  # nothing invented
    r = await ledger.api.get(
        f"{API}/analytics/payment-methods", headers=ledger.headers, params={"month": "2025-08"}
    )
    assert r.json()["items"][0]["payment_method"] == "UNKNOWN"


async def test_invalid_rows_are_reported_and_cannot_be_included(ledger: Ledger) -> None:
    data = csv_of(line(), line(name="bad", amount="₹-50"), line(name="", amount="₹10.00"))
    batch = await validated(ledger, data)
    p = batch["preview"]
    assert p["status_counts"]["INVALID"] == 2
    assert [e["row_number"] for e in p["invalid_rows"]] == [2, 3]
    assert p["invalid_rows"][0]["errors"][0]["code"] == "AMOUNT_NOT_POSITIVE"
    assert p["balance"] == {
        "file_total_paise": 8_000,  # read loosely: "₹-50" counts as ₹50 of money in the file
        "imported": {"count": 1, "total_paise": 2_000},
        "left_out": {"count": 0, "total_paise": 0},
        "invalid": {"count": 2, "total_paise": 6_000},
        "balanced": True,  # every rupee in the file is either imported or shown as invalid
    }
    r = await ledger.api.patch(
        f"{API}/imports/{batch['id']}/rows/2", headers=ledger.headers, json={"included": True}
    )
    assert (r.status_code, r.json()["code"]) == (422, "IMPORT_ROW_INVALID")
    done = await post(ledger, batch["id"], "commit")
    assert (done.json()["summary"]["imported"], done.json()["summary"]["invalid"]) == (1, 2)


async def test_likely_duplicates_are_skipped_until_included(ledger: Ledger) -> None:
    batch = await validated(ledger, csv_of(line(), line(), line(name="coffee")))
    statuses = [(r["status"], r["included"]) for r in await rows(ledger, batch["id"])]
    assert statuses == [("VALID", True), ("LIKELY_DUPLICATE", False), ("VALID", True)]
    assert batch["preview"]["duplicates"]["likely"] == [{"row_number": 2, "duplicate_of": 1}]
    r = await ledger.api.patch(
        f"{API}/imports/{batch['id']}/rows/2", headers=ledger.headers, json={"included": True}
    )
    assert r.json()["included"] is True
    refreshed = (
        await ledger.api.get(f"{API}/imports/{batch['id']}", headers=ledger.headers)
    ).json()
    assert refreshed["preview"]["included"]["count"] == 3
    done = (await post(ledger, batch["id"], "commit")).json()
    assert (done["summary"]["imported"], done["summary"]["skipped"]) == (3, 0)


async def test_possible_duplicates_are_imported_but_flagged(ledger: Ledger) -> None:
    data = csv_of(
        line(name="snacks", created="August 1, 2025 9:00 AM"),
        line(name="snacks", created="August 1, 2025 7:00 PM"),
    )
    batch = await validated(ledger, data)
    assert [r["status"] for r in await rows(ledger, batch["id"])] == ["POSSIBLE_DUPLICATE"] * 2
    assert batch["preview"]["included"]["count"] == 2
    skip = await ledger.api.patch(
        f"{API}/imports/{batch['id']}/rows/2", headers=ledger.headers, json={"included": False}
    )
    assert skip.status_code == 200
    done = (await post(ledger, batch["id"], "commit")).json()
    assert (done["summary"]["imported"], done["summary"]["skipped"]) == (1, 1)


async def test_rows_matching_the_ledger_are_flagged(ledger: Ledger) -> None:
    await ledger.expense(2_000, occurred_on="2025-08-01", description="Tea")
    batch = await validated(ledger, csv_of(line(name="tea")))
    assert batch["preview"]["status_counts"]["POSSIBLE_DUPLICATE"] == 1


async def test_commit_refuses_when_data_changed_since_validation(ledger: Ledger) -> None:
    batch = await validated(ledger, csv_of(line(name="tea")))
    await ledger.expense(2_000, occurred_on="2025-08-01", description="tea")
    r = await post(ledger, batch["id"], "commit")
    assert (r.status_code, r.json()["code"], r.json()["rows"]) == (409, "IMPORT_STALE", [1])
    again = await post(ledger, batch["id"], "validate")
    assert again.json()["preview"]["status_counts"]["POSSIBLE_DUPLICATE"] == 1
    assert (await post(ledger, batch["id"], "commit")).status_code == 200


async def test_reconciliation_failure_rolls_everything_back(
    ledger: Ledger, admin_conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    batch = await validated(ledger, SAMPLE.read_bytes())
    original = TransactionService.insert_imported_in_transaction

    async def drop_one(self: TransactionService, user_id: object, rows: list[object]) -> None:
        await original(self, user_id, rows[:-1])  # type: ignore[arg-type]

    monkeypatch.setattr(TransactionService, "insert_imported_in_transaction", drop_one)
    r = await post(ledger, batch["id"], "commit")
    assert (r.status_code, r.json()["code"]) == (409, "IMPORT_RECONCILIATION_FAILED")
    assert r.json()["ledger"] == {"count": 18, "total_paise": 2_825_100 - 79_900}
    assert await admin_conn.fetchval("SELECT count(*) FROM app.transactions") == 0
    assert await admin_conn.fetchval("SELECT count(*) FROM app.trips") == 0  # also rolled back
    failed = (await ledger.api.get(f"{API}/imports/{batch['id']}", headers=ledger.headers)).json()
    assert (failed["status"], failed["summary"]["error"]) == (
        "FAILED",
        "IMPORT_RECONCILIATION_FAILED",
    )


async def test_investment_rows_go_into_the_investment_account(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    data = csv_of(line(name="SIP", category="Investment", amount="₹5,000.00"), line())
    batch = await committed(ledger, data)
    assert batch["summary"]["by_type"]["INVESTMENT"] == {"count": 1, "total_paise": 500_000}
    row = await admin_conn.fetchrow("SELECT * FROM app.transactions WHERE type = 'INVESTMENT'")
    assert str(row["to_account_id"]) == ledger.investments
    assert str(row["from_account_id"]) == ledger.bank
    s = await ledger.api.get(
        f"{API}/analytics/summary", headers=ledger.headers, params={"month": "2025-08"}
    )
    assert (s.json()["investments_paise"], s.json()["expenses_paise"]) == (500_000, 2_000)


async def test_investment_without_an_account_is_a_row_error(ledger: Ledger) -> None:
    batch = (await upload(ledger, csv_of(line(category="Investment")))).json()
    options = batch["options"] | {"investment": {"enabled": True, "account_id": None}}
    await confirm(ledger, batch, **options)
    r = await post(ledger, batch["id"], "validate")
    errors = r.json()["preview"]["invalid_rows"][0]["errors"]
    assert errors[0]["code"] == "INVESTMENT_ACCOUNT_REQUIRED"


async def test_categories_file_adds_categories_with_no_expenses(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    categories = b"Name,Total Expenses\nFlat,\xe2\x82\xb912000\nDad Hospital,0\nFood,5\n"
    r = await upload(ledger, csv_of(line()), categories=categories)
    batch = r.json()
    await confirm(ledger, batch)
    await post(ledger, batch["id"], "validate")
    await post(ledger, batch["id"], "commit")
    rows_ = await admin_conn.fetch(
        "SELECT name, is_active FROM app.categories WHERE name IN ('Flat', 'Dad Hospital')"
    )
    assert sorted((r["name"], r["is_active"]) for r in rows_) == [
        ("Dad Hospital", True),
        ("Flat", False),
    ]


async def test_mapping_and_options_are_validated(ledger: Ledger) -> None:
    batch = (await upload(ledger, SAMPLE.read_bytes())).json()
    bad_mapping = await ledger.api.put(
        f"{API}/imports/{batch['id']}/mapping",
        headers=ledger.headers,
        json={
            "mapping": {"occurred_on": "Date", "description": "Nope"},
            "options": batch["options"],
        },
    )
    assert bad_mapping.status_code == 422
    assert bad_mapping.json()["code"] == "IMPORT_MAPPING_INVALID"
    assert "column 'Nope' is not in the file" in bad_mapping.json()["problems"]
    options = batch["options"] | {
        "payment_accounts": {"UPI": ledger.card, "CARD": ledger.card, "CASH": ledger.cash}
    }
    bad_options = await confirm(ledger, batch, **options)
    assert (bad_options.status_code, bad_options.json()["code"]) == (422, "IMPORT_OPTIONS_INVALID")
    bad_tz = await confirm(ledger, batch, timezone="Mars/Base")
    assert bad_tz.status_code == 422


async def test_a_different_timezone_changes_created_times(
    ledger: Ledger, admin_conn: asyncpg.Connection
) -> None:
    await committed(ledger, csv_of(line(created="August 1, 2025 9:00 AM")), timezone="UTC")
    created = await admin_conn.fetchval(
        "SELECT created_at AT TIME ZONE 'UTC' FROM app.transactions"
    )
    assert str(created) == "2025-08-01 09:00:00"


@pytest.mark.parametrize(
    ("data", "status", "code"),
    [
        (b"", 422, "IMPORT_FILE_INVALID"),
        (b"Date,Name\n", 422, "IMPORT_FILE_INVALID"),
        (b"\xff\xfe\x00bad", 422, "IMPORT_FILE_INVALID"),
        (b"x" * (5 * 1024 * 1024 + 1), 413, "IMPORT_TOO_LARGE"),
    ],
)
async def test_bad_files(ledger: Ledger, data: bytes, status: int, code: str) -> None:
    r = await upload(ledger, data)
    assert (r.status_code, r.json()["code"]) == (status, code)


async def test_upload_requires_a_file(ledger: Ledger) -> None:
    r = await ledger.api.post(f"{API}/imports", headers=ledger.headers)
    assert r.status_code == 422


# ---- export ------------------------------------------------------------------------------------


async def test_export_round_trips_through_the_importer(ledger: Ledger) -> None:
    batch = await committed(ledger, SAMPLE.read_bytes())
    r = await ledger.api.get(f"{API}/imports/{batch['id']}/export", headers=ledger.headers)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    exported = read_csv(r.content)
    assert exported.headers[:8] == [
        "Date",
        "Name",
        "Category",
        "Amount",
        "Notes",
        "Created",
        "Payment Method",
        "Trip",
    ]
    assert exported.rows[0][:8] == [
        "August 17, 2025",
        "chicken",
        "Food",
        "₹400.00",
        "",
        "August 17, 2025 11:33 AM",
        "UPI",
        "",
    ]
    any_account = uuid.uuid4()
    options = ImportOptions(
        payment_accounts={"UPI": any_account, "CARD": any_account, "CASH": any_account},
        investment_enabled=False,
        investment_category_names=(),
        investment_account_id=None,
        timezone="Asia/Kolkata",
        inactive_categories=(),
    )
    empty = PlanContext([], set(), set())
    plans = [
        plan_import(f.headers, f.rows, suggest_mapping(f.headers), options, empty)
        for f in (read_csv(SAMPLE.read_bytes()), exported)
    ]

    def facts(plan: ImportPlan) -> list[tuple[object, ...]]:
        return [
            (
                p.occurred_on,
                p.description,
                p.amount_paise,
                p.notes,
                p.created_at,
                p.payment_method,
                p.category_name,
                p.trip_name,
            )
            for p in (o.parsed for o in plan.rows)
            if p is not None
        ]

    assert len(facts(plans[0])) == 19
    assert facts(plans[1]) == facts(plans[0])


async def test_export_escapes_formulas(ledger: Ledger) -> None:
    batch = await committed(ledger, csv_of(line(name="=HYPERLINK(evil)"), line(name="-tip")))
    r = await ledger.api.get(f"{API}/imports/{batch['id']}/export", headers=ledger.headers)
    names = [row[1] for row in read_csv(r.content).rows]
    assert names == ["'=HYPERLINK(evil)", "'-tip"]


async def test_export_after_rollback_marks_rows_deleted(ledger: Ledger) -> None:
    batch = await committed(ledger, csv_of(line()))
    await post(ledger, batch["id"], "rollback")
    r = await ledger.api.get(f"{API}/imports/{batch['id']}/export", headers=ledger.headers)
    assert read_csv(r.content).rows[0][-1] == "yes"
