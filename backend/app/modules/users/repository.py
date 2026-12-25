import uuid
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.users.models import User, UserSyncState


class UserRepository:
    """Data access only. Row visibility is enforced by RLS plus the caller's transaction context."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_subject(self, auth_subject: str) -> User | None:
        result = await self._session.execute(select(User).where(User.auth_subject == auth_subject))
        return result.scalar_one_or_none()

    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        result = await self._session.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    async def insert_if_absent(self, auth_subject: str, email: str | None) -> User | None:
        """Race-safe create. Returns None if a concurrent request created the user first."""
        stmt = (
            pg_insert(User)
            .values(auth_subject=auth_subject, email=email)
            .on_conflict_do_nothing(index_elements=[User.auth_subject])
            .returning(User)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def ensure_sync_state(self, user_id: uuid.UUID) -> None:
        stmt = (
            pg_insert(UserSyncState)
            .values(user_id=user_id)
            .on_conflict_do_nothing(index_elements=[UserSyncState.user_id])
        )
        await self._session.execute(stmt)

    async def update(self, user_id: uuid.UUID, values: dict[str, Any]) -> User:
        stmt = (
            update(User)
            .where(User.id == user_id)
            .values(**values, updated_at=func.now())
            .returning(User)
            .execution_options(populate_existing=True)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one()
