from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.modules.sync.schemas import PullOut, PushIn, PushOut
from app.modules.sync.service import SyncService
from app.modules.users.deps import AuthenticatedUser

router = APIRouter(prefix="/sync", tags=["sync"])
SessionDep = Annotated[AsyncSession, Depends(get_session)]


@router.post("/push", response_model=PushOut, response_model_exclude_none=True)
async def push(body: PushIn, user: AuthenticatedUser, session: SessionDep) -> PushOut:
    """Apply queued changes from a device. Always 200: each operation carries its own result."""
    return await SyncService(session).push(user, body)


@router.get("/pull", response_model=PullOut)
async def pull(
    user: AuthenticatedUser,
    session: SessionDep,
    cursor: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> PullOut:
    """Changes after `cursor`, oldest first. Call again with `next_cursor` while `has_more`."""
    return await SyncService(session).pull(user, cursor, limit)
