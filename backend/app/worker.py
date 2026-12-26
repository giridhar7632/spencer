"""Background worker: runs periodic jobs. Task 12 adds recurring materialisation and reports.

Run with `python -m app.worker` (or `--once` to run every job a single time and exit).
Each job is idempotent, so running two workers or restarting mid-job is safe.
"""

import argparse
import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings, get_settings
from app.core.db import build_engine
from app.core.logging import configure_logging

log = structlog.get_logger(__name__)

# Long enough for a phone that was offline for weeks to replay its outbox safely.
PROCESSED_OPERATIONS_RETENTION = timedelta(days=30)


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


@dataclass(frozen=True)
class Job:
    name: str
    every: timedelta
    run: Callable[[AsyncEngine], Awaitable[int]]


JOBS = (Job("purge_processed_operations", timedelta(hours=6), purge_processed_operations),)


async def run_once(engine: AsyncEngine) -> dict[str, int]:
    results: dict[str, int] = {}
    for job in JOBS:
        results[job.name] = await job.run(engine)
        log.info("job_done", job=job.name, affected=results[job.name])
    return results


async def run_forever(engine: AsyncEngine, tick: timedelta = timedelta(minutes=1)) -> None:
    loop = asyncio.get_running_loop()
    next_run = {job.name: loop.time() for job in JOBS}
    while True:
        for job in JOBS:
            if loop.time() >= next_run[job.name]:
                try:
                    affected = await job.run(engine)
                    log.info("job_done", job=job.name, affected=affected)
                except Exception as exc:  # one failing job must not stop the others
                    log.error("job_failed", job=job.name, error_type=type(exc).__name__)
                next_run[job.name] = loop.time() + job.every.total_seconds()
        await asyncio.sleep(tick.total_seconds())


async def main(settings: Settings, once: bool) -> None:
    configure_logging(settings.log_level, settings.log_max_string_length)
    engine = build_engine(settings)
    try:
        if once:
            await run_once(engine)
        else:
            await run_forever(engine)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Spencer background worker")
    parser.add_argument("--once", action="store_true", help="run every job once and exit")
    args = parser.parse_args()
    asyncio.run(main(get_settings(), args.once))
