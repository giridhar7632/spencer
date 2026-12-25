import uuid

from sqlalchemy import select

from app.modules.income.models import IncomeSource
from app.shared.base_repository import BaseRepository


class IncomeSourceRepository(BaseRepository[IncomeSource]):
    model = IncomeSource
    has_unique_name = True

    async def list_all(self, user_id: uuid.UUID, *, include_inactive: bool) -> list[IncomeSource]:
        stmt = select(IncomeSource).where(
            IncomeSource.user_id == user_id, IncomeSource.deleted_at.is_(None)
        )
        if not include_inactive:
            stmt = stmt.where(IncomeSource.is_active.is_(True))
        result = await self.session.execute(stmt.order_by(IncomeSource.name))
        return list(result.scalars())
