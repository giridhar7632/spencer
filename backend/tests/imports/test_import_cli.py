import uuid

import asyncpg
import pytest

from app import cli
from tests.imports.helpers import SAMPLE
from tests.ledger_setup import Ledger

pytestmark = pytest.mark.integration


@pytest.fixture
def cli_env(app_rw_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", app_rw_url)  # the CLI runs as the runtime role


async def user_id(admin_conn: asyncpg.Connection) -> uuid.UUID:
    return uuid.UUID(str(await admin_conn.fetchval("SELECT id FROM app.users")))


async def test_dry_run_writes_nothing(
    cli_env: None,
    ledger: Ledger,
    admin_conn: asyncpg.Connection,
    capsys: pytest.CaptureFixture[str],
) -> None:
    batch_id = await cli.import_notion(await user_id(admin_conn), SAMPLE, None, commit=False)
    out = capsys.readouterr().out
    assert "19 rows read" in out
    assert "to import: 19 rows, ₹28,251" in out
    assert "inactive category 'Home' used 1x (2025-08-12 to 2025-08-12)" in out
    assert "dry run" in out
    assert await admin_conn.fetchval("SELECT count(*) FROM app.transactions") == 0
    status = await admin_conn.fetchval(
        "SELECT status FROM app.import_batches WHERE id=$1", batch_id
    )
    assert status == "VALIDATED"


async def test_commit_then_rollback(
    cli_env: None,
    ledger: Ledger,
    admin_conn: asyncpg.Connection,
    capsys: pytest.CaptureFixture[str],
) -> None:
    uid = await user_id(admin_conn)
    batch_id = await cli.import_notion(uid, SAMPLE, None, commit=True)
    out = capsys.readouterr().out
    assert "imported 19 rows (₹28,251)" in out
    assert "reconciled: ledger holds 19 rows, ₹28,251" in out
    assert await admin_conn.fetchval("SELECT count(*) FROM app.transactions") == 19
    result = await cli.rollback_import(uid, batch_id)
    assert (result["transactions"], len(result["categories_removed"])) == (19, 3)


def test_cli_reports_errors_cleanly(
    cli_env: None, ledger: Ledger, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["import-notion", "--user-id", str(uuid.uuid4()), "--file", str(SAMPLE)])
    assert code == 1
    assert "error NOT_FOUND" in capsys.readouterr().err
