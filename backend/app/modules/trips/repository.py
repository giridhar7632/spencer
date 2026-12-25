import uuid

from sqlalchemy import select

from app.modules.trips.models import Trip
from app.shared.base_repository import BaseRepository


class TripRepository(BaseRepository[Trip]):
    model = Trip
    has_unique_name = True

    async def list_all(self, user_id: uuid.UUID) -> list[Trip]:
        result = await self.session.execute(
            select(Trip)
            .where(Trip.user_id == user_id, Trip.deleted_at.is_(None))
            .order_by(Trip.start_on.desc().nulls_last(), Trip.name)
        )
        return list(result.scalars())
