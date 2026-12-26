import uuid
from datetime import date

from sqlalchemy import select

from app.modules.recurring.models import RecurringTransaction
from app.shared.base_repository import BaseRepository


class RecurringRepository(BaseRepository[RecurringTransaction]):
    model = RecurringTransaction

    async def list_all(self, user_id: uuid.UUID) -> list[RecurringTransaction]:
        r = RecurringTransaction
        result = await self.session.execute(
            select(r)
            .where(r.user_id == user_id, r.deleted_at.is_(None))
            .order_by(r.next_occurrence_on, r.description)
        )
        return list(result.scalars())

    async def due(self, user_id: uuid.UUID, today: date) -> list[RecurringTransaction]:
        r = RecurringTransaction
        result = await self.session.execute(
            select(r)
            .where(
                r.user_id == user_id,
                r.deleted_at.is_(None),
                r.is_active.is_(True),
                r.next_occurrence_on <= today,
            )
            .order_by(r.id)
            .with_for_update()
        )
        return list(result.scalars())
