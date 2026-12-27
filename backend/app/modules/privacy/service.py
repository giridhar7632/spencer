from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.db import user_transaction
from app.modules.jobs.queue import enqueue_in
from app.modules.privacy.deletion import JOB_KIND
from app.modules.privacy.export import build_export
from app.modules.sync.service import SyncService
from app.modules.users.service import CurrentUser, UserService


class PrivacyService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._sync = SyncService(session)
        self._users = UserService(session)

    async def export(self, user: CurrentUser) -> bytes:
        data = await self._sync.snapshot(user)
        profile = {
            "id": user.id,
            "email": user.email,
            "display_name": user.display_name,
            "timezone": user.timezone,
            "base_currency": user.base_currency,
            "created_at": user.created_at,
        }
        return build_export(profile, data, utcnow())

    async def request_deletion(self, user: CurrentUser) -> None:
        """Marks the account deleted (every token is refused from now on) and queues the purge,
        in one transaction, so there is never a deleted account without its job."""
        async with user_transaction(self._session, user.id):
            await self._users.mark_deleted_in_transaction(user.id, utcnow())
            await enqueue_in(
                self._session,
                JOB_KIND,
                # Ids only, like every job (no email or names).
                {"user_id": str(user.id), "auth_subject": user.auth_subject},
                dedupe_key=f"{JOB_KIND}:{user.id}",
            )
