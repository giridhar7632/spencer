import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.modules.trips.schemas import TripOut, TripPatch, TripPut
from app.modules.trips.service import TripService
from app.modules.users.deps import AuthenticatedUser

router = APIRouter(prefix="/trips", tags=["trips"])
SessionDep = Annotated[AsyncSession, Depends(get_session)]


@router.get("", response_model=list[TripOut])
async def list_trips(user: AuthenticatedUser, session: SessionDep) -> list[TripOut]:
    return [TripOut.model_validate(t) for t in await TripService(session).list_all(user)]


@router.put("/{trip_id}", response_model=TripOut, responses={201: {"model": TripOut}})
async def put_trip(
    trip_id: uuid.UUID,
    body: TripPut,
    response: Response,
    user: AuthenticatedUser,
    session: SessionDep,
) -> TripOut:
    trip, created = await TripService(session).put(user, trip_id, body)
    response.status_code = 201 if created else 200
    return TripOut.model_validate(trip)


@router.patch("/{trip_id}", response_model=TripOut)
async def patch_trip(
    trip_id: uuid.UUID, body: TripPatch, user: AuthenticatedUser, session: SessionDep
) -> TripOut:
    return TripOut.model_validate(await TripService(session).patch(user, trip_id, body))
