from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.modules.analytics.periods import MONTH_PATTERN, Month
from app.modules.reports.schemas import MonthlyReportOut, ReportListOut
from app.modules.reports.service import ReportService
from app.modules.users.deps import AuthenticatedUser

router = APIRouter(prefix="/reports", tags=["reports"])
SessionDep = Annotated[AsyncSession, Depends(get_session)]


@router.get("/monthly", response_model=ReportListOut)
async def list_monthly_reports(
    user: AuthenticatedUser,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=36)] = 12,
) -> ReportListOut:
    """Headline figures for recent months, newest first, starting from the current month."""
    return await ReportService(session).list_months(user, limit)


@router.get("/monthly/{month}", response_model=MonthlyReportOut)
async def monthly_report(
    month: Annotated[str, Path(pattern=MONTH_PATTERN, description="YYYY-MM")],
    user: AuthenticatedUser,
    session: SessionDep,
) -> MonthlyReportOut:
    """The full monthly summary, computed from the ledger on every request."""
    return await ReportService(session).monthly(user, Month.parse(month))
