import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.modules.categories.schemas import CategoryOut, CategoryPatch, CategoryPut
from app.modules.categories.service import CategoryService
from app.modules.users.deps import AuthenticatedUser

router = APIRouter(prefix="/categories", tags=["categories"])
SessionDep = Annotated[AsyncSession, Depends(get_session)]


@router.get("", response_model=list[CategoryOut])
async def list_categories(
    user: AuthenticatedUser, session: SessionDep, include_inactive: Annotated[bool, Query()] = False
) -> list[CategoryOut]:
    """Active categories by default. `include_inactive=true` also returns history-only ones."""
    rows = await CategoryService(session).list_all(user, include_inactive=include_inactive)
    return [CategoryOut.model_validate(r) for r in rows]


@router.put("/{category_id}", response_model=CategoryOut, responses={201: {"model": CategoryOut}})
async def put_category(
    category_id: uuid.UUID,
    body: CategoryPut,
    response: Response,
    user: AuthenticatedUser,
    session: SessionDep,
) -> CategoryOut:
    category, created = await CategoryService(session).put(user, category_id, body)
    response.status_code = 201 if created else 200
    return CategoryOut.model_validate(category)


@router.patch("/{category_id}", response_model=CategoryOut)
async def patch_category(
    category_id: uuid.UUID, body: CategoryPatch, user: AuthenticatedUser, session: SessionDep
) -> CategoryOut:
    return CategoryOut.model_validate(await CategoryService(session).patch(user, category_id, body))


@router.delete("/{category_id}", status_code=204)
async def delete_category(
    category_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep
) -> Response:
    """Soft delete. Returns 409 CATEGORY_IN_USE while anything references it."""
    await CategoryService(session).delete(user, category_id)
    return Response(status_code=204)
