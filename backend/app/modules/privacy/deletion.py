"""The account-deletion job: purge the rows, then remove the Supabase sign-in.

Both steps are idempotent, so a retried job (or a second worker) is harmless: purging a user
that is already gone deletes nothing, and Supabase answering 404 counts as done.
"""

import uuid

import httpx
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

log = structlog.get_logger(__name__)

JOB_KIND = "delete_user"


class SupabaseAdmin:
    """DELETE /auth/v1/admin/users/{id} with the service-role key (server-only secret)."""

    def __init__(self, base_url: str, service_role_key: str, client: httpx.AsyncClient) -> None:
        self._url = base_url.rstrip("/")
        self._key = service_role_key
        self._client = client

    async def delete_user(self, auth_subject: str) -> None:
        r = await self._client.delete(
            f"{self._url}/auth/v1/admin/users/{auth_subject}",
            headers={"apikey": self._key, "Authorization": f"Bearer {self._key}"},
            timeout=10.0,
        )
        if r.status_code == 404:
            return  # already gone
        r.raise_for_status()  # anything else: the job retries with backoff


async def purge_user(engine: AsyncEngine, user_id: uuid.UUID) -> int:
    """Delete the user row; every user-owned table cascades from it. 1 if purged, else 0."""
    async with engine.begin() as conn:
        result = await conn.execute(text("SELECT app.purge_user(:id)"), {"id": user_id})
        return int(result.scalar_one())


async def run_deletion(
    engine: AsyncEngine, user_id: uuid.UUID, auth_subject: str, admin: SupabaseAdmin | None
) -> int:
    purged = await purge_user(engine, user_id)
    if admin is None:
        log.warning("supabase_user_not_deleted", reason="no service role key configured")
    else:
        await admin.delete_user(auth_subject)
    return purged
