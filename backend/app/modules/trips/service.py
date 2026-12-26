import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.db import user_transaction
from app.core.errors import NotFoundError, UnprocessableError
from app.core.ids import uuid7
from app.modules.trips.domain import dates_are_ordered
from app.modules.trips.models import Trip
from app.modules.trips.repository import TripRepository
from app.modules.trips.schemas import TripPatch, TripPut
from app.modules.users.service import CurrentUser


class TripDatesInvalidError(UnprocessableError):
    code = "TRIP_DATES_INVALID"
    title = "A trip cannot end before it starts"


class TripNotFoundError(UnprocessableError):
    code = "TRIP_NOT_FOUND"
    title = "Trip does not exist"


class TripService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = TripRepository(session)

    async def list_all(self, user: CurrentUser) -> list[Trip]:
        async with user_transaction(self._session, user.id):
            return await self._repo.list_all(user.id)

    async def put(self, user: CurrentUser, trip_id: uuid.UUID, body: TripPut) -> tuple[Trip, bool]:
        async with user_transaction(self._session, user.id):
            return await self.upsert_in_transaction(user.id, trip_id, body)

    # ---- sync (called inside the caller's transaction) ------------------------------------

    async def upsert_in_transaction(
        self,
        user_id: uuid.UUID,
        trip_id: uuid.UUID,
        body: TripPut,
        client_updated_at: datetime | None = None,
    ) -> tuple[Trip, bool]:
        values = body.model_dump()
        existing = await self._repo.get(user_id, trip_id, include_deleted=True, lock=True)
        if existing is None:
            saved = await self._repo.save(
                user_id,
                Trip(id=trip_id, **values),
                is_new=True,
                client_updated_at=client_updated_at,
            )
            return saved, True
        restored = existing.deleted_at is not None
        changed = self._repo.apply_changes(existing, values)
        if not (changed or restored):
            return existing, False  # idempotent replay
        existing.deleted_at = None  # a PUT for a deleted id restores it
        saved = await self._repo.save(
            user_id, existing, is_new=False, client_updated_at=client_updated_at
        )
        return saved, False

    async def delete_in_transaction(
        self, user_id: uuid.UUID, trip_id: uuid.UUID, client_updated_at: datetime | None = None
    ) -> Trip | None:
        """Tombstone. Transactions keep pointing at it (history stays intact)."""
        trip = await self._repo.get(user_id, trip_id, lock=True)
        if trip is None:
            return None
        trip.deleted_at = utcnow()
        return await self._repo.save(
            user_id, trip, is_new=False, client_updated_at=client_updated_at
        )

    async def get_for_sync(self, user_id: uuid.UUID, trip_id: uuid.UUID) -> Trip | None:
        return await self._repo.get(user_id, trip_id, include_deleted=True, lock=True)

    async def changes_since(self, user_id: uuid.UUID, cursor: int, limit: int) -> list[Trip]:
        return await self._repo.changes_since(user_id, cursor, limit)

    async def patch(self, user: CurrentUser, trip_id: uuid.UUID, body: TripPatch) -> Trip:
        changes = {name: getattr(body, name) for name in body.model_fields_set}
        async with user_transaction(self._session, user.id):
            trip = await self._repo.get(user.id, trip_id, lock=True)
            if trip is None:
                raise NotFoundError("Trip not found")
            if not changes:
                return trip
            start = changes.get("start_on", trip.start_on)
            end = changes.get("end_on", trip.end_on)
            if not dates_are_ordered(start, end):
                raise TripDatesInvalidError()
            if not self._repo.apply_changes(trip, changes):
                return trip
            return await self._repo.save(user.id, trip, is_new=False)

    async def ensure_exists(self, user_id: uuid.UUID, trip_id: uuid.UUID) -> Trip:
        """For other modules (inside their transaction)."""
        trip = await self._repo.get(user_id, trip_id)
        if trip is None:
            raise TripNotFoundError()
        return trip

    async def list_in_transaction(self, user_id: uuid.UUID) -> list[Trip]:
        """For other modules (inside their transaction)."""
        return await self._repo.list_all(user_id)

    async def create_in_transaction(self, user_id: uuid.UUID, name: str) -> Trip:
        trip = Trip(id=uuid7(), name=name[:80], start_on=None, end_on=None, notes=None)
        return await self._repo.save(user_id, trip, is_new=True)

    async def delete_if_unused_in_transaction(self, user_id: uuid.UUID, trip_id: uuid.UUID) -> bool:
        trip = await self._repo.get(user_id, trip_id, lock=True)
        if trip is None or await self._repo.is_in_use(user_id, trip_id):
            return False
        trip.deleted_at = utcnow()
        await self._repo.save(user_id, trip, is_new=False)
        return True
