from typing import Annotated, Literal

import structlog
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.migrations import current_revision, expected_head

router = APIRouter(prefix="/health", tags=["health"])
log = structlog.get_logger(__name__)


class LiveResponse(BaseModel):
    status: Literal["ok"]


class ReadyResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    checks: dict[str, str]


@router.get("/live", response_model=LiveResponse)
async def live() -> LiveResponse:
    """Process is up. Does not touch dependencies."""
    return LiveResponse(status="ok")


@router.get(
    "/ready",
    response_model=ReadyResponse,
    responses={503: {"model": ReadyResponse, "description": "A dependency is not ready"}},
)
async def ready(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ReadyResponse | JSONResponse:
    """Database reachable and migrated to the code's Alembic head."""
    checks: dict[str, str] = {}
    try:
        await session.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:
        log.warning("readiness_database_failed", error_type=type(exc).__name__)
        checks["database"] = "unreachable"
        checks["migrations"] = "unknown"
    else:
        revision = await current_revision(session)
        checks["migrations"] = "ok" if revision == expected_head() else "not_at_head"

    if all(v == "ok" for v in checks.values()):
        return ReadyResponse(status="ok", checks=checks)
    return JSONResponse(
        ReadyResponse(status="unavailable", checks=checks).model_dump(), status_code=503
    )
