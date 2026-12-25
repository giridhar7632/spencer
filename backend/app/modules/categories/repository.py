import uuid

from sqlalchemy import select, text

from app.modules.categories.models import Category
from app.shared.base_repository import BaseRepository

# (table, column) pairs that reference categories. A category referenced by a live row cannot be
# deleted; deactivate it instead. Extend this list whenever a table gains a category FK
# (recurring_transactions arrives in Task 12).
REFERENCING_COLUMNS: tuple[tuple[str, str], ...] = (
    ("categories", "parent_id"),
    ("transactions", "category_id"),
)


class CategoryRepository(BaseRepository[Category]):
    model = Category
    has_unique_name = True

    async def list_all(self, user_id: uuid.UUID, *, include_inactive: bool) -> list[Category]:
        stmt = select(Category).where(Category.user_id == user_id, Category.deleted_at.is_(None))
        if not include_inactive:
            stmt = stmt.where(Category.is_active.is_(True))
        result = await self.session.execute(
            stmt.order_by(Category.sort_order.nulls_last(), Category.name)
        )
        return list(result.scalars())

    async def is_in_use(self, user_id: uuid.UUID, category_id: uuid.UUID) -> bool:
        for table, column in REFERENCING_COLUMNS:
            # table/column come from the constant above, never from input.
            query = text(
                f"SELECT EXISTS (SELECT 1 FROM app.{table} "  # noqa: S608
                f"WHERE user_id = :user_id AND {column} = :category_id AND deleted_at IS NULL)"
            )
            result = await self.session.execute(
                query, {"user_id": user_id, "category_id": category_id}
            )
            if result.scalar_one():
                return True
        return False
