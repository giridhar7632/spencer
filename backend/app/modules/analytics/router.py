from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.db import get_session
from app.core.errors import UnprocessableError
from app.modules.analytics.periods import MONTH_PATTERN, Month, local_today
from app.modules.analytics.schemas import (
    AccountsOut,
    CashOut,
    CategoriesOut,
    CompareOut,
    CreditCardsOut,
    PaymentMethodsOut,
    SummaryOut,
    TrendsOut,
)
from app.modules.analytics.service import AnalyticsService
from app.modules.users.deps import AuthenticatedUser
from app.modules.users.service import CurrentUser

router = APIRouter(prefix="/analytics", tags=["analytics"])
SessionDep = Annotated[AsyncSession, Depends(get_session)]
MonthParam = Annotated[
    str | None,
    Query(pattern=MONTH_PATTERN, description="YYYY-MM; defaults to the current local month"),
]
MAX_RANGE_DAYS = 366 * 5


class InvalidDateRangeError(UnprocessableError):
    code = "INVALID_DATE_RANGE"
    title = "Date range is invalid"


def resolve_month(user: CurrentUser, value: str | None) -> Month:
    """An explicit month, or the user's current month in their own timezone."""
    return Month.parse(value) if value else Month.of(local_today(utcnow(), user.timezone))


@router.get("/summary", response_model=SummaryOut)
async def summary(
    user: AuthenticatedUser, session: SessionDep, month: MonthParam = None
) -> SummaryOut:
    """Income, expenses, investments, savings, savings rate and net cash flow for one month."""
    return await AnalyticsService(session).summary(user, resolve_month(user, month))


@router.get("/categories", response_model=CategoriesOut)
async def categories(
    user: AuthenticatedUser,
    session: SessionDep,
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
) -> CategoriesOut:
    """Net spending per category over an inclusive date range (default: the current month)."""
    if date_from is None and date_to is None:
        current = resolve_month(user, None)
        date_from, date_to = current.start, current.last_day
    if date_from is None or date_to is None:
        raise InvalidDateRangeError("send both from and to, or neither")
    if date_from > date_to:
        raise InvalidDateRangeError("from must not be after to")
    if (date_to - date_from).days > MAX_RANGE_DAYS:
        raise InvalidDateRangeError("range may cover at most five years")
    return await AnalyticsService(session).categories(user, date_from, date_to)


@router.get("/payment-methods", response_model=PaymentMethodsOut)
async def payment_methods(
    user: AuthenticatedUser, session: SessionDep, month: MonthParam = None
) -> PaymentMethodsOut:
    """Spending per payment method. Old imported rows without a method appear as UNKNOWN."""
    return await AnalyticsService(session).payment_methods(user, resolve_month(user, month))


@router.get("/accounts", response_model=AccountsOut)
async def accounts(
    user: AuthenticatedUser, session: SessionDep, month: MonthParam = None
) -> AccountsOut:
    """Spending per account the money was paid from (refunds count against the same account)."""
    return await AnalyticsService(session).accounts(user, resolve_month(user, month))


@router.get("/trends", response_model=TrendsOut)
async def trends(
    user: AuthenticatedUser,
    session: SessionDep,
    months: Annotated[int, Query(ge=1, le=60)] = 12,
    until: MonthParam = None,
) -> TrendsOut:
    """Monthly income, expenses and investments for the last `months` months, zero-filled."""
    return await AnalyticsService(session).trends(user, resolve_month(user, until), months)


@router.get("/cash", response_model=CashOut)
async def cash(user: AuthenticatedUser, session: SessionDep, month: MonthParam = None) -> CashOut:
    """Cash withdrawn from the bank, cash spent, and cash left at the end of the month."""
    return await AnalyticsService(session).cash(user, resolve_month(user, month))


@router.get("/credit-cards", response_model=CreditCardsOut)
async def credit_cards(
    user: AuthenticatedUser, session: SessionDep, month: MonthParam = None
) -> CreditCardsOut:
    """Card spending, bill payments and what is still owed at month end.

    Bill payments are transfers, so they never add to spending.
    """
    return await AnalyticsService(session).credit_cards(user, resolve_month(user, month))


@router.get("/compare", response_model=CompareOut)
async def compare(
    user: AuthenticatedUser, session: SessionDep, month: MonthParam = None
) -> CompareOut:
    """This month against the previous month, overall and per category."""
    return await AnalyticsService(session).compare(user, resolve_month(user, month))
