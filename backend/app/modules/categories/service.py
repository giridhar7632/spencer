import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.db import user_transaction
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.core.ids import uuid7
from app.modules.categories.models import Category
from app.modules.categories.repository import CategoryRepository
from app.modules.categories.schemas import CategoryPatch, CategoryPut
from app.modules.categories.seed import DEFAULT_CATEGORIES
from app.modules.users.service import CurrentUser


class CategoryInUseError(ConflictError):
    code = "CATEGORY_IN_USE"
    title = "Category is in use; deactivate it instead of deleting it"


class CategoryNotFoundError(UnprocessableError):
    code = "CATEGORY_NOT_FOUND"
    title = "Category does not exist"


class CategoryKindImmutableError(ConflictError):
    code = "CATEGORY_KIND_IMMUTABLE"
    title = "A category's kind cannot be changed"


class CategoryService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = CategoryRepository(session)

    async def list_all(
        self, user: CurrentUser, *, include_inactive: bool = False
    ) -> list[Category]:
        async with user_transaction(self._session, user.id):
            return await self._repo.list_all(user.id, include_inactive=include_inactive)

    async def put(
        self, user: CurrentUser, category_id: uuid.UUID, body: CategoryPut
    ) -> tuple[Category, bool]:
        values = body.model_dump()
        async with user_transaction(self._session, user.id):
            existing = await self._repo.get(user.id, category_id, include_deleted=True, lock=True)
            if existing is None:
                category = Category(id=category_id, **values)
                return await self._repo.save(user.id, category, is_new=True), True
            if existing.kind != values["kind"]:
                raise CategoryKindImmutableError()
            restored = existing.deleted_at is not None
            changed = self._repo.apply_changes(existing, values)
            if not (changed or restored):
                return existing, False  # idempotent replay
            existing.deleted_at = None  # a PUT for a deleted id restores it
            return await self._repo.save(user.id, existing, is_new=False), False

    async def patch(
        self, user: CurrentUser, category_id: uuid.UUID, body: CategoryPatch
    ) -> Category:
        changes = {name: getattr(body, name) for name in body.model_fields_set}
        async with user_transaction(self._session, user.id):
            category = await self._require(user.id, category_id)
            if not changes:
                return category
            if not self._repo.apply_changes(category, changes):
                return category
            return await self._repo.save(user.id, category, is_new=False)

    async def delete(self, user: CurrentUser, category_id: uuid.UUID) -> None:
        """Soft delete (tombstone). Refused while anything references the category."""
        async with user_transaction(self._session, user.id):
            category = await self._require(user.id, category_id)
            if await self._repo.is_in_use(user.id, category_id):
                raise CategoryInUseError()
            category.deleted_at = utcnow()
            await self._repo.save(user.id, category, is_new=False)

    async def seed_defaults(self, user_id: uuid.UUID) -> tuple[int, int]:
        """Create the default categories that do not exist yet. Returns (created, skipped)."""
        created = skipped = 0
        async with user_transaction(self._session, user_id):
            for default in DEFAULT_CATEGORIES:
                if await self._repo.find_id_by_name(user_id, default.name) is not None:
                    skipped += 1
                    continue
                category = Category(
                    id=uuid7(),
                    name=default.name,
                    kind=default.kind,
                    icon=default.icon,
                    color=default.color,
                    is_active=default.is_active,
                    sort_order=(created + skipped) * 10,
                )
                await self._repo.save(user_id, category, is_new=True)
                created += 1
        return created, skipped

    async def list_in_transaction(self, user_id: uuid.UUID) -> list[Category]:
        """For other modules: every live category, including inactive ones."""
        return await self._repo.list_all(user_id, include_inactive=True)

    async def create_in_transaction(
        self,
        user_id: uuid.UUID,
        *,
        name: str,
        kind: str,
        is_active: bool,
        notion_page_id: str | None = None,
    ) -> Category:
        category = Category(
            id=uuid7(),
            name=name[:60],
            kind=kind,
            is_active=is_active,
            notion_page_id=notion_page_id,
        )
        return await self._repo.save(user_id, category, is_new=True)

    async def delete_if_unused_in_transaction(
        self, user_id: uuid.UUID, category_id: uuid.UUID
    ) -> bool:
        category = await self._repo.get(user_id, category_id, lock=True)
        if category is None or await self._repo.is_in_use(user_id, category_id):
            return False
        category.deleted_at = utcnow()
        await self._repo.save(user_id, category, is_new=False)
        return True

    async def ensure_exists(self, user_id: uuid.UUID, category_id: uuid.UUID) -> Category:
        """For other modules (inside their transaction). Inactive categories are still valid:
        they stay usable for history, imports and edits; pickers just hide them."""
        category = await self._repo.get(user_id, category_id)
        if category is None:
            raise CategoryNotFoundError()
        return category

    async def _require(self, user_id: uuid.UUID, category_id: uuid.UUID) -> Category:
        category = await self._repo.get(user_id, category_id, lock=True)
        if category is None:
            raise NotFoundError("Category not found")
        return category
