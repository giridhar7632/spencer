from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.db import get_session
from app.modules.privacy.service import PrivacyService
from app.modules.users.deps import AuthenticatedUser

router = APIRouter(prefix="/me", tags=["me"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]


@router.get(
    "/export",
    response_class=Response,
    responses={200: {"content": {"application/zip": {}}, "description": "Everything, as a zip"}},
)
async def export_me(user: AuthenticatedUser, session: SessionDep) -> Response:
    """Every record you have, as JSON and as one CSV per kind of record."""
    data = await PrivacyService(session).export(user)
    name = f"spencer-export-{utcnow().date().isoformat()}.zip"
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@router.delete("", status_code=202, responses={202: {"description": "Deletion scheduled"}})
async def delete_me(user: AuthenticatedUser, session: SessionDep) -> Response:
    """Deletes your account. Sign-in stops working at once; every row is removed by a
    background job within minutes, then your Supabase sign-in is deleted too."""
    await PrivacyService(session).request_deletion(user)
    return Response(status_code=202)
