"""Background worker.

    python -m app.worker                    # run forever
    python -m app.worker --once             # schedule and run everything due once, then exit
    python -m app.worker --once --today 2027-01-06   # test hook: pretend it is that date

Every 15 minutes it enqueues one `materialize_recurring` job per user with due rules (a dedupe
key keeps one live job per user), and any number of workers drain the queue: jobs are claimed
with FOR UPDATE SKIP LOCKED, send heartbeats while running, and are returned to the queue if
their worker goes silent. Every job is idempotent (deterministic occurrence ids), so a retry or
a second worker never creates a duplicate.
"""

import argparse
import asyncio
import contextlib
import os
import socket
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import httpx
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import utcnow
from app.core.config import Settings, get_settings
from app.core.db import build_engine, build_sessionmaker, user_transaction
from app.core.logging import configure_logging
from app.modules.jobs.queue import ClaimedJob, JobQueue
from app.modules.privacy.deletion import JOB_KIND as DELETE_USER
from app.modules.privacy.deletion import SupabaseAdmin, run_deletion
from app.modules.recurring.service import RecurringService, local_today

log = structlog.get_logger(__name__)

# Long enough for a phone that was offline for weeks to replay its outbox safely.
PROCESSED_OPERATIONS_RETENTION = timedelta(days=30)
MATERIALIZE_EVERY = timedelta(minutes=15)
HEARTBEAT_EVERY = timedelta(seconds=20)
STALE_AFTER = timedelta(minutes=2)
POLL_EVERY = timedelta(seconds=5)
PURGE_EVERY = timedelta(hours=6)
FINISHED_JOB_RETENTION = timedelta(days=7)


async def purge_processed_operations(
    engine: AsyncEngine, older_than: timedelta = PROCESSED_OPERATIONS_RETENTION
) -> int:
    """Delete replay records older than the retention window. Returns how many were removed.

    Runs as the API role; RLS limits that role to one user, so the delete goes through the
    narrow SECURITY DEFINER function created by migration 0006.
    """
    async with engine.begin() as conn:
        result = await conn.execute(
            text("SELECT app.purge_processed_operations(make_interval(secs => :secs))"),
            {"secs": older_than.total_seconds()},
        )
        return int(result.scalar_one())


class Worker:
    def __init__(
        self,
        engine: AsyncEngine,
        worker_id: str | None = None,
        supabase_admin: SupabaseAdmin | None = None,
    ) -> None:
        self.engine = engine
        self.id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
        self.queue = JobQueue(engine)
        self._sessions = build_sessionmaker(engine)
        self._admin = supabase_admin
        self._handlers: dict[str, Callable[[dict[str, Any]], Awaitable[int]]] = {
            "materialize_recurring": self._materialize,
            DELETE_USER: self._delete_user,
        }

    # ---- scheduling --------------------------------------------------------------------------

    async def schedule_materialization(self, at: datetime | None = None) -> int:
        """One job per user whose rules are due at `at` (their local date). Returns how many."""
        at = at or utcnow()
        async with self.engine.begin() as conn:
            users = (
                await conn.execute(
                    text("SELECT user_id FROM app.users_with_due_rules(:at)"), {"at": at}
                )
            ).scalars()
            user_ids = [str(u) for u in users]
        added = 0
        for user_id in user_ids:
            added += await self.queue.enqueue(
                "materialize_recurring",
                {"user_id": user_id, "at": at.isoformat()},
                dedupe_key=f"materialize_recurring:{user_id}",
            )
        return added

    # ---- running -----------------------------------------------------------------------------

    async def work(self, limit: int = 1000) -> int:
        """Claim and run jobs until none are due (or `limit` ran). Returns how many ran."""
        done = 0
        while done < limit:
            job = await self.queue.claim(self.id)
            if job is None:
                return done
            await self._run(job)
            done += 1
        return done

    async def _run(self, job: ClaimedJob) -> None:
        handler = self._handlers.get(job.kind)
        beat = asyncio.create_task(self._heartbeat(job.id))
        try:
            if handler is None:
                raise RuntimeError(f"no handler for job kind {job.kind!r}")
            affected = await handler(job.payload)
        except Exception as exc:  # the job retries; the worker keeps going
            status = await self.queue.fail(job, self.id, f"{type(exc).__name__}: {exc}")
            log.error("job_failed", job=job.kind, job_id=job.id, attempts=job.attempts, now=status)
        else:
            await self.queue.complete(job.id, self.id)
            log.info("job_done", job=job.kind, job_id=job.id, affected=affected)
        finally:
            beat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await beat

    async def _heartbeat(self, job_id: int) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_EVERY.total_seconds())
            await self.queue.heartbeat(job_id, self.id)

    async def _materialize(self, payload: dict[str, Any]) -> int:
        user_id = payload["user_id"]
        at = datetime.fromisoformat(payload["at"])
        async with self._sessions() as session, user_transaction(session, user_id):
            timezone = (
                await session.execute(
                    text("SELECT timezone FROM app.users WHERE id = :id"), {"id": user_id}
                )
            ).scalar_one()
            return await RecurringService(session).materialize_in_transaction(
                user_id, local_today(timezone, at)
            )

    async def _delete_user(self, payload: dict[str, Any]) -> int:
        return await run_deletion(
            self.engine, uuid.UUID(payload["user_id"]), payload["auth_subject"], self._admin
        )


async def run_once(
    engine: AsyncEngine, at: datetime | None = None, supabase_admin: SupabaseAdmin | None = None
) -> dict[str, int]:
    worker = Worker(engine, supabase_admin=supabase_admin)
    results = {
        "reaped": await worker.queue.reap(STALE_AFTER),
        "scheduled": await worker.schedule_materialization(at),
        "ran": await worker.work(),
        "purged_operations": await purge_processed_operations(engine),
        "purged_jobs": await worker.queue.purge(FINISHED_JOB_RETENTION),
    }
    log.info("worker_once", **results)
    return results


async def run_forever(engine: AsyncEngine, supabase_admin: SupabaseAdmin | None = None) -> None:
    worker = Worker(engine, supabase_admin=supabase_admin)
    loop = asyncio.get_running_loop()
    next_schedule = next_purge = loop.time()
    while True:
        try:
            await worker.queue.reap(STALE_AFTER)
            if loop.time() >= next_schedule:
                await worker.schedule_materialization()
                next_schedule = loop.time() + MATERIALIZE_EVERY.total_seconds()
            if loop.time() >= next_purge:
                await purge_processed_operations(engine)
                await worker.queue.purge(FINISHED_JOB_RETENTION)
                next_purge = loop.time() + PURGE_EVERY.total_seconds()
            await worker.work()
        except Exception as exc:  # e.g. the database restarting; try again next tick
            log.error("worker_tick_failed", error_type=type(exc).__name__)
        await asyncio.sleep(POLL_EVERY.total_seconds())


def noon_utc(day: date) -> datetime:
    """A moment that is `day` in every timezone from UTC-11 to UTC+11 (the test hook)."""
    return datetime.combine(day, time(12), tzinfo=UTC)


async def main(settings: Settings, once: bool, today: date | None) -> None:
    configure_logging(settings.log_level, settings.log_max_string_length)
    engine = build_engine(settings)
    client = httpx.AsyncClient()
    key = settings.supabase_service_role_key
    admin = SupabaseAdmin(settings.supabase_url, key.get_secret_value(), client) if key else None
    try:
        if once:
            await run_once(engine, noon_utc(today) if today else None, admin)
        else:
            await run_forever(engine, admin)
    finally:
        await client.aclose()
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Spencer background worker")
    parser.add_argument("--once", action="store_true", help="run everything due once and exit")
    parser.add_argument(
        "--today", type=date.fromisoformat, help="test hook: pretend it is this date"
    )
    args = parser.parse_args()
    if args.today and not args.once:
        parser.error("--today only works with --once")
    asyncio.run(main(get_settings(), args.once, args.today))
