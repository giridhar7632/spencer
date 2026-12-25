from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.modules.users.deps import AuthenticatedUser
from app.modules.users.schemas import MeResponse, UpdateMeRequest
from app.modules.users.service import UserService

router = APIRouter(prefix="/me", tags=["me"])

_AUTH_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"description": "Missing, invalid or expired access token"},
    403: {"description": "Account deleted"},
    503: {"description": "Signing keys unavailable; retry"},
}


@router.get("", response_model=MeResponse, responses=_AUTH_RESPONSES)
async def get_me(user: AuthenticatedUser) -> MeResponse:
    """Current user. The first call after sign-up creates the user row."""
    return MeResponse.model_validate(user)


@router.patch("", response_model=MeResponse, responses=_AUTH_RESPONSES)
async def update_me(
    body: UpdateMeRequest,
    user: AuthenticatedUser,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> MeResponse:
    updated = await UserService(session).update_profile(user, body)
    return MeResponse.model_validate(updated)
