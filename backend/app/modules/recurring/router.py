import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.modules.recurring.schemas import PreviewOut, RecurringOut, RecurringPut
from app.modules.recurring.service import RecurringService
from app.modules.users.deps import AuthenticatedUser

router = APIRouter(prefix="/recurring", tags=["recurring"])
SessionDep = Annotated[AsyncSession, Depends(get_session)]


@router.get("", response_model=list[RecurringOut])
async def list_rules(user: AuthenticatedUser, session: SessionDep) -> list[RecurringOut]:
    return [RecurringOut.model_validate(r) for r in await RecurringService(session).list_all(user)]


@router.put("/{rule_id}", response_model=RecurringOut, responses={201: {"model": RecurringOut}})
async def put_rule(
    rule_id: uuid.UUID,
    body: RecurringPut,
    response: Response,
    user: AuthenticatedUser,
    session: SessionDep,
) -> RecurringOut:
    """Create or replace. Changing the schedule affects future occurrences only."""
    rule, created = await RecurringService(session).put(user, rule_id, body)
    response.status_code = 201 if created else 200
    return RecurringOut.model_validate(rule)


@router.delete("/{rule_id}", status_code=204)
async def delete_rule(rule_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep) -> None:
    await RecurringService(session).delete(user, rule_id)


@router.post("/{rule_id}/pause", response_model=RecurringOut)
async def pause_rule(
    rule_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep
) -> RecurringOut:
    return RecurringOut.model_validate(
        await RecurringService(session).set_active(user, rule_id, False)
    )


@router.post("/{rule_id}/resume", response_model=RecurringOut)
async def resume_rule(
    rule_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep
) -> RecurringOut:
    """Continues from today. The paused period is not filled in."""
    return RecurringOut.model_validate(
        await RecurringService(session).set_active(user, rule_id, True)
    )


@router.get("/{rule_id}/preview", response_model=PreviewOut)
async def preview_rule(
    rule_id: uuid.UUID,
    user: AuthenticatedUser,
    session: SessionDep,
    count: Annotated[int, Query(ge=1, le=24)] = 6,
) -> PreviewOut:
    return PreviewOut(dates=await RecurringService(session).preview(user, rule_id, count))
