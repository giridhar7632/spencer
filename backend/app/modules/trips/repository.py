import uuid

from sqlalchemy import select, text

from app.modules.trips.models import Trip
from app.shared.base_repository import BaseRepository


class TripRepository(BaseRepository[Trip]):
    model = Trip
    has_unique_name = True

    async def is_in_use(self, user_id: uuid.UUID, trip_id: uuid.UUID) -> bool:
        result = await self.session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM app.transactions WHERE user_id = :user_id"
                " AND trip_id = :trip_id AND deleted_at IS NULL)"
            ),
            {"user_id": user_id, "trip_id": trip_id},
        )
        return bool(result.scalar_one())

    async def list_all(self, user_id: uuid.UUID) -> list[Trip]:
        result = await self.session.execute(
            select(Trip)
            .where(Trip.user_id == user_id, Trip.deleted_at.is_(None))
            .order_by(Trip.start_on.desc().nulls_last(), Trip.name)
        )
        return list(result.scalars())
