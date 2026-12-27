import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import set_rls_context, user_transaction
from app.core.errors import ForbiddenError, NotFoundError
from app.core.security import TokenClaims
from app.modules.users.models import User
from app.modules.users.repository import UserRepository
from app.modules.users.schemas import UpdateMeRequest


class UserDeletedError(ForbiddenError):
    code = "USER_DELETED"
    title = "Account has been deleted"


@dataclass(frozen=True, slots=True)
class CurrentUser:
    """The authenticated principal. Every user-scoped service takes one of these."""

    id: uuid.UUID
    auth_subject: str
    email: str | None
    display_name: str | None
    timezone: str
    base_currency: str
    created_at: datetime

    @classmethod
    def from_model(cls, user: User) -> "CurrentUser":
        return cls(
            id=user.id,
            auth_subject=user.auth_subject,
            email=user.email,
            display_name=user.display_name,
            timezone=user.timezone,
            base_currency=user.base_currency,
            created_at=user.created_at,
        )


class UserService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = UserRepository(session)

    async def resolve(self, claims: TokenClaims) -> CurrentUser:
        """Map verified token claims to our user, creating it on first sight (JIT provisioning)."""
        async with self._session.begin():
            await set_rls_context(self._session, auth_subject=claims.subject)
            user = await self._repo.get_by_subject(claims.subject)
            if user is None:
                user = await self._repo.insert_if_absent(claims.subject, claims.email)
                if user is None:  # lost a race with a concurrent first request
                    user = await self._repo.get_by_subject(claims.subject)
                if user is None:  # pragma: no cover - would mean RLS or the DB is misconfigured
                    raise RuntimeError("user provisioning failed")
                await set_rls_context(self._session, user_id=user.id)
                await self._repo.ensure_sync_state(user.id)
            elif user.deleted_at is not None:
                raise UserDeletedError()
            elif claims.email and claims.email != user.email:
                await set_rls_context(self._session, user_id=user.id)
                user = await self._repo.update(user.id, {"email": claims.email})
            return CurrentUser.from_model(user)

    async def get_current(self, user_id: uuid.UUID) -> CurrentUser:
        """Load a user by id (admin CLI). Raises NotFoundError for unknown or deleted users."""
        async with user_transaction(self._session, user_id):
            user = await self._repo.get_by_id(user_id)
        if user is None or user.deleted_at is not None:
            raise NotFoundError("User not found")
        return CurrentUser.from_model(user)

    async def update_profile(self, current: CurrentUser, request: UpdateMeRequest) -> CurrentUser:
        changes = {name: getattr(request, name) for name in request.model_fields_set}
        if not changes:
            return current
        async with user_transaction(self._session, current.id):
            user = await self._repo.update(current.id, changes)
            return CurrentUser.from_model(user)

    async def mark_deleted_in_transaction(self, user_id: uuid.UUID, at: datetime) -> None:
        """For the privacy module: from now on every token for this user is refused
        (USER_DELETED). The rows themselves are purged by the deletion job."""
        await self._repo.update(user_id, {"deleted_at": at})
