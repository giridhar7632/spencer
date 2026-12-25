import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import user_transaction
from app.core.errors import NotFoundError, UnprocessableError
from app.modules.accounts.service import AccountService
from app.modules.income.models import IncomeSource
from app.modules.income.repository import IncomeSourceRepository
from app.modules.income.schemas import IncomeSourcePatch, IncomeSourcePut
from app.modules.users.service import CurrentUser


class IncomeSourceNotFoundError(UnprocessableError):
    code = "INCOME_SOURCE_NOT_FOUND"
    title = "Income source does not exist"


class IncomeSourceService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = IncomeSourceRepository(session)
        self._accounts = AccountService(session)

    async def list_all(
        self, user: CurrentUser, *, include_inactive: bool = False
    ) -> list[IncomeSource]:
        async with user_transaction(self._session, user.id):
            return await self._repo.list_all(user.id, include_inactive=include_inactive)

    async def get(self, user: CurrentUser, source_id: uuid.UUID) -> IncomeSource:
        async with user_transaction(self._session, user.id):
            return await self._require(user.id, source_id)

    async def put(
        self, user: CurrentUser, source_id: uuid.UUID, body: IncomeSourcePut
    ) -> tuple[IncomeSource, bool]:
        values = body.model_dump()
        async with user_transaction(self._session, user.id):
            if body.default_account_id is not None:
                await self._accounts.ensure_usable(user.id, body.default_account_id)
            existing = await self._repo.get(user.id, source_id, include_deleted=True, lock=True)
            if existing is None:
                source = IncomeSource(id=source_id, **values)
                return await self._repo.save(user.id, source, is_new=True), True
            restored = existing.deleted_at is not None
            changed = self._repo.apply_changes(existing, values)
            if not (changed or restored):
                return existing, False  # idempotent replay
            existing.deleted_at = None  # a PUT for a deleted id restores it
            return await self._repo.save(user.id, existing, is_new=False), False

    async def patch(
        self, user: CurrentUser, source_id: uuid.UUID, body: IncomeSourcePatch
    ) -> IncomeSource:
        changes = {name: getattr(body, name) for name in body.model_fields_set}
        async with user_transaction(self._session, user.id):
            source = await self._require(user.id, source_id, lock=True)
            if not changes:
                return source
            account_id = changes.get("default_account_id")
            if account_id is not None:
                await self._accounts.ensure_usable(user.id, account_id)
            if not self._repo.apply_changes(source, changes):
                return source
            return await self._repo.save(user.id, source, is_new=False)

    async def ensure_exists(self, user_id: uuid.UUID, source_id: uuid.UUID) -> IncomeSource:
        """For other modules (inside their transaction)."""
        source = await self._repo.get(user_id, source_id)
        if source is None:
            raise IncomeSourceNotFoundError()
        return source

    async def _require(
        self, user_id: uuid.UUID, source_id: uuid.UUID, *, lock: bool = False
    ) -> IncomeSource:
        source = await self._repo.get(user_id, source_id, lock=lock)
        if source is None:
            raise NotFoundError("Income source not found")
        return source
