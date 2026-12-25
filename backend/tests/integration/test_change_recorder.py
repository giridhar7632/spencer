"""ChangeRecorder and BaseRepository.save: versioning and the per-user sequence."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.db import build_engine, build_sessionmaker, user_transaction
from app.core.ids import uuid7
from app.modules.accounts.models import Account
from app.modules.accounts.repository import AccountRepository
from app.shared.change_recorder import ChangeRecorder
from tests.conftest import make_settings

pytestmark = pytest.mark.integration

MakeUser = Callable[[str], Awaitable[uuid.UUID]]


@pytest.fixture
async def sessions(app_rw_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    settings: Settings = make_settings(database_url=app_rw_url)
    engine = build_engine(settings, pool_size=30)
    yield build_sessionmaker(engine)
    await engine.dispose()


def new_account(name: str) -> Account:
    return Account(
        id=uuid7(),
        name=name,
        type="BANK",
        institution=None,
        opening_balance_paise=0,
        opening_balance_on=None,
        is_archived=False,
        sort_order=0,
    )


async def test_sequence_starts_at_one_and_increments(
    sessions: async_sessionmaker[AsyncSession], make_user: MakeUser
) -> None:
    user = await make_user("a")
    async with sessions() as session, user_transaction(session, user):
        recorder = ChangeRecorder(session)
        assert [await recorder.next_seq(user) for _ in range(3)] == [1, 2, 3]


async def test_sequences_are_independent_per_user(
    sessions: async_sessionmaker[AsyncSession], make_user: MakeUser
) -> None:
    a, b = await make_user("a"), await make_user("b")
    async with sessions() as session, user_transaction(session, a):
        await ChangeRecorder(session).next_seq(a, 5)
    async with sessions() as session, user_transaction(session, b):
        assert await ChangeRecorder(session).next_seq(b) == 1


async def test_range_allocation_returns_last_number(
    sessions: async_sessionmaker[AsyncSession], make_user: MakeUser
) -> None:
    user = await make_user("a")
    async with sessions() as session, user_transaction(session, user):
        recorder = ChangeRecorder(session)
        assert await recorder.next_seq(user, 10) == 10  # reserves 1..10 (used by bulk import)
        assert await recorder.next_seq(user) == 11


async def test_rolled_back_write_does_not_consume_a_number(
    sessions: async_sessionmaker[AsyncSession], make_user: MakeUser
) -> None:
    user = await make_user("a")
    with pytest.raises(RuntimeError, match="boom"):
        async with sessions() as session, user_transaction(session, user):
            await ChangeRecorder(session).next_seq(user)
            raise RuntimeError("boom")
    async with sessions() as session, user_transaction(session, user):
        assert await ChangeRecorder(session).next_seq(user) == 1


async def test_missing_sync_state_is_a_loud_error(
    sessions: async_sessionmaker[AsyncSession], admin_conn: asyncpg.Connection
) -> None:
    user = uuid.uuid4()
    await admin_conn.execute("INSERT INTO app.users (id, auth_subject) VALUES ($1, 'orphan')", user)
    async with sessions() as session:
        with pytest.raises(RuntimeError, match="user_sync_state"):
            async with user_transaction(session, user):
                await ChangeRecorder(session).next_seq(user)


async def test_save_stamps_version_and_sequence(
    sessions: async_sessionmaker[AsyncSession], make_user: MakeUser
) -> None:
    user = await make_user("a")
    async with sessions() as session, user_transaction(session, user):
        repo = AccountRepository(session)
        account = await repo.save(user, new_account("One"), is_new=True)
        assert (account.version, account.server_seq) == (1, 1)
        account.name = "One renamed"
        account = await repo.save(user, account, is_new=False)
        assert (account.version, account.server_seq) == (2, 2)
        other = await repo.save(user, new_account("Two"), is_new=True)
        assert (other.version, other.server_seq) == (1, 3)


async def test_concurrent_writers_get_unique_gapless_sequence_numbers(
    sessions: async_sessionmaker[AsyncSession], make_user: MakeUser, admin_conn: asyncpg.Connection
) -> None:
    user = await make_user("racer")

    async def write(i: int) -> None:
        async with sessions() as session, user_transaction(session, user):
            await AccountRepository(session).save(user, new_account(f"Account {i}"), is_new=True)

    await asyncio.gather(*(write(i) for i in range(25)))
    seqs = [r["server_seq"] for r in await admin_conn.fetch("SELECT server_seq FROM app.accounts")]
    assert sorted(seqs) == list(range(1, 26))
    assert await admin_conn.fetchval("SELECT last_seq FROM app.user_sync_state") == 25


async def test_a_later_writer_waits_so_sequence_order_equals_commit_order(
    sessions: async_sessionmaker[AsyncSession], make_user: MakeUser
) -> None:
    """The anomaly a global sequence allows: B takes a higher number but commits first."""
    user = await make_user("order")
    first_has_number = asyncio.Event()
    release_first = asyncio.Event()
    commit_order: list[str] = []
    numbers: dict[str, int] = {}

    async def first() -> None:
        async with sessions() as session, user_transaction(session, user):
            numbers["first"] = await ChangeRecorder(session).next_seq(user)
            first_has_number.set()
            await release_first.wait()  # hold the transaction open
        commit_order.append("first")

    async def second() -> None:
        await first_has_number.wait()
        async with sessions() as session, user_transaction(session, user):
            numbers["second"] = await ChangeRecorder(session).next_seq(user)  # blocks on the lock
        commit_order.append("second")

    t1, t2 = asyncio.create_task(first()), asyncio.create_task(second())
    await first_has_number.wait()
    await asyncio.sleep(0.3)
    assert "second" not in numbers  # still waiting for the first transaction to finish
    release_first.set()
    await asyncio.gather(t1, t2)
    assert commit_order == ["first", "second"]
    assert numbers == {"first": 1, "second": 2}
