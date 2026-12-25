import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.modules.income.schemas import IncomeSourceOut, IncomeSourcePatch, IncomeSourcePut
from app.modules.income.service import IncomeSourceService
from app.modules.users.deps import AuthenticatedUser

router = APIRouter(prefix="/income-sources", tags=["income"])
SessionDep = Annotated[AsyncSession, Depends(get_session)]


@router.get("", response_model=list[IncomeSourceOut])
async def list_income_sources(
    user: AuthenticatedUser, session: SessionDep, include_inactive: Annotated[bool, Query()] = False
) -> list[IncomeSourceOut]:
    rows = await IncomeSourceService(session).list_all(user, include_inactive=include_inactive)
    return [IncomeSourceOut.model_validate(r) for r in rows]


@router.get("/{source_id}", response_model=IncomeSourceOut)
async def get_income_source(
    source_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep
) -> IncomeSourceOut:
    return IncomeSourceOut.model_validate(await IncomeSourceService(session).get(user, source_id))


@router.put(
    "/{source_id}", response_model=IncomeSourceOut, responses={201: {"model": IncomeSourceOut}}
)
async def put_income_source(
    source_id: uuid.UUID,
    body: IncomeSourcePut,
    response: Response,
    user: AuthenticatedUser,
    session: SessionDep,
) -> IncomeSourceOut:
    source, created = await IncomeSourceService(session).put(user, source_id, body)
    response.status_code = 201 if created else 200
    return IncomeSourceOut.model_validate(source)


@router.patch("/{source_id}", response_model=IncomeSourceOut)
async def patch_income_source(
    source_id: uuid.UUID, body: IncomeSourcePatch, user: AuthenticatedUser, session: SessionDep
) -> IncomeSourceOut:
    return IncomeSourceOut.model_validate(
        await IncomeSourceService(session).patch(user, source_id, body)
    )
