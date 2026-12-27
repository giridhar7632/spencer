"""A Postgres job queue for the worker (plan section 4).

- `enqueue` with a dedupe key adds nothing while a job with the same key is queued or running.
- `claim` takes the oldest due job with FOR UPDATE SKIP LOCKED, so two workers never take the
  same job and neither waits on the other.
- A running job's worker sends a heartbeat; `reap` returns jobs whose worker went silent to the
  queue, so a crashed worker's job is picked up again.
- A failure retries with backoff until `max_attempts`, then the job is marked failed.
"""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from app.core.clock import utcnow

_ENQUEUE_SQL = text(
    "INSERT INTO app.jobs (kind, payload, dedupe_key, run_at)"
    " VALUES (:kind, CAST(:payload AS jsonb), :key, :run_at)"
    " ON CONFLICT (dedupe_key)"
    "   WHERE dedupe_key IS NOT NULL AND status IN ('queued','running')"
    " DO NOTHING RETURNING id"
)


async def enqueue_in(
    executor: AsyncConnection | AsyncSession,
    kind: str,
    payload: dict[str, Any] | None = None,
    *,
    dedupe_key: str | None = None,
    run_at: datetime | None = None,
) -> bool:
    """Enqueue inside the caller's transaction, so the job exists only if that work commits."""
    result = await executor.execute(
        _ENQUEUE_SQL,
        {
            "kind": kind,
            "payload": json.dumps(payload or {}),
            "key": dedupe_key,
            "run_at": run_at or utcnow(),
        },
    )
    return result.scalar_one_or_none() is not None


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    id: int
    kind: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int


class JobQueue:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def enqueue(
        self,
        kind: str,
        payload: dict[str, Any] | None = None,
        *,
        dedupe_key: str | None = None,
        run_at: datetime | None = None,
    ) -> bool:
        """Returns False when a live job with the same dedupe key already exists."""
        async with self._engine.begin() as conn:
            return await enqueue_in(conn, kind, payload, dedupe_key=dedupe_key, run_at=run_at)

    async def claim(self, worker_id: str) -> ClaimedJob | None:
        async with self._engine.begin() as conn:
            row = (
                await conn.execute(
                    text(
                        "UPDATE app.jobs SET status = 'running', locked_by = :worker,"
                        "   locked_at = :now, heartbeat_at = :now, attempts = attempts + 1"
                        " WHERE id = ("
                        "   SELECT id FROM app.jobs"
                        "    WHERE status = 'queued' AND run_at <= :now"
                        "    ORDER BY run_at, id"
                        "    FOR UPDATE SKIP LOCKED LIMIT 1)"
                        " RETURNING id, kind, payload, attempts, max_attempts"
                    ),
                    {"worker": worker_id, "now": utcnow()},
                )
            ).first()
        if row is None:
            return None
        return ClaimedJob(row.id, row.kind, dict(row.payload), row.attempts, row.max_attempts)

    async def heartbeat(self, job_id: int, worker_id: str) -> bool:
        """False if the job is no longer ours (it was reaped after a long pause)."""
        return await self._update(
            "UPDATE app.jobs SET heartbeat_at = :now"
            " WHERE id = :id AND locked_by = :worker AND status = 'running' RETURNING id",
            job_id,
            worker_id,
        )

    async def complete(self, job_id: int, worker_id: str) -> bool:
        return await self._update(
            "UPDATE app.jobs SET status = 'done', finished_at = :now, last_error = NULL"
            " WHERE id = :id AND locked_by = :worker AND status = 'running' RETURNING id",
            job_id,
            worker_id,
        )

    async def fail(self, job: ClaimedJob, worker_id: str, error: str) -> str:
        """Retry later with backoff, or give up after max_attempts. Returns the new status."""
        final = job.attempts >= job.max_attempts
        retry_at = utcnow() + timedelta(seconds=min(3600, 30 * 2 ** (job.attempts - 1)))
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE app.jobs SET status = :status, last_error = :error,"
                    "   run_at = :retry_at, locked_by = NULL, finished_at = :finished"
                    " WHERE id = :id AND locked_by = :worker"
                ),
                {
                    "status": "failed" if final else "queued",
                    "error": error[:500],
                    "retry_at": retry_at,
                    "finished": utcnow() if final else None,
                    "id": job.id,
                    "worker": worker_id,
                },
            )
        return "failed" if final else "queued"

    async def reap(self, stale_after: timedelta) -> int:
        """Return running jobs whose worker stopped sending heartbeats to the queue."""
        async with self._engine.begin() as conn:
            result = await conn.execute(
                text(
                    "UPDATE app.jobs SET status = 'queued', locked_by = NULL"
                    " WHERE status = 'running' AND heartbeat_at < :cutoff RETURNING id"
                ),
                {"cutoff": utcnow() - stale_after},
            )
            return len(result.all())

    async def purge(self, older_than: timedelta) -> int:
        async with self._engine.begin() as conn:
            result = await conn.execute(
                text(
                    "DELETE FROM app.jobs WHERE status IN ('done','failed')"
                    " AND finished_at < :cutoff RETURNING id"
                ),
                {"cutoff": utcnow() - older_than},
            )
            return len(result.all())

    async def _update(self, sql: str, job_id: int, worker_id: str) -> bool:
        async with self._engine.begin() as conn:
            result = await conn.execute(
                text(sql), {"now": utcnow(), "id": job_id, "worker": worker_id}
            )
            return result.first() is not None
