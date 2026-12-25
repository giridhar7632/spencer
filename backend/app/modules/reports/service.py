"""The monthly report: analytics figures plus deterministic insights, computed on request.

The stored snapshot for push notifications (plan section 16) arrives with Task 17; this
endpoint always computes live so it reflects edits to past months.
"""

from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.modules.analytics.definitions import MonthFigures
from app.modules.analytics.periods import Month, elapsed_days, local_today
from app.modules.analytics.schemas import CategoriesOut, RateChangeOut
from app.modules.analytics.service import AnalyticsService, change_out, summary_of
from app.modules.reports.insights import CategoryAmount, InsightInputs, build_insights
from app.modules.reports.schemas import (
    InsightOut,
    MonthlyReportOut,
    ReportCards,
    ReportCash,
    ReportChanges,
    ReportListItem,
    ReportListOut,
)
from app.modules.users.service import CurrentUser

TOP_CATEGORIES = 5


def _amounts(categories: CategoriesOut) -> list[CategoryAmount]:
    return [
        CategoryAmount(str(c.category_id or ""), c.name, c.amount_paise) for c in categories.items
    ]


def _has_activity(f: MonthFigures) -> bool:
    return any((f.income, f.expense_gross, f.refunds, f.investments))


class ReportService:
    def __init__(self, session: AsyncSession) -> None:
        self._analytics = AnalyticsService(session)

    async def monthly(self, user: CurrentUser, month: Month) -> MonthlyReportOut:
        today = local_today(utcnow(), user.timezone)
        days_counted = elapsed_days(month, today)
        # Count spending days only over the part of the month that has happened.
        window_end = date.fromordinal(month.start.toordinal() + days_counted)
        snap = await self._analytics.month_snapshot(user, month, window_end)
        previous_card = await self._previous_card_spending(user, month, snap.previous)

        insights = build_insights(
            InsightInputs(
                month_name=month.name,
                figures=snap.figures,
                previous=snap.previous,
                has_previous=_has_activity(snap.previous),
                categories=_amounts(snap.categories),
                previous_categories=_amounts(snap.previous_categories),
                cash_withdrawn_paise=snap.cash.withdrawals_paise,
                cash_spent_paise=snap.cash.spending_paise,
                card_spending_paise=snap.cards.spending_paise,
                previous_card_spending_paise=previous_card,
                days_counted=days_counted,
                days_without_spending=days_counted - snap.spend_days,
            )
        )
        cur_rate, prev_rate = snap.figures.savings_rate_bps, snap.previous.savings_rate_bps
        return MonthlyReportOut(
            month=str(month),
            title=f"{month.name} {month.year}",
            is_partial=days_counted < month.days,
            days_counted=days_counted,
            summary=summary_of(month, snap.figures),
            top_categories=[c for c in snap.categories.items if c.amount_paise > 0][
                :TOP_CATEGORIES
            ],
            payment_methods=snap.payment_methods.items,
            cash=ReportCash(
                withdrawals_paise=snap.cash.withdrawals_paise,
                spending_paise=snap.cash.spending_paise,
                remaining_paise=snap.cash.remaining_paise,
            ),
            credit_cards=ReportCards(
                spending_paise=snap.cards.spending_paise,
                bill_payments_paise=snap.cards.bill_payments_paise,
                outstanding_paise=snap.cards.outstanding_paise,
            ),
            changes=ReportChanges(
                previous_month=str(month.previous()),
                income=change_out(snap.figures.income, snap.previous.income),
                expenses=change_out(snap.figures.expenses, snap.previous.expenses),
                investments=change_out(snap.figures.investments, snap.previous.investments),
                savings=change_out(snap.figures.savings, snap.previous.savings),
                savings_rate=RateChangeOut(
                    current_bps=cur_rate,
                    previous_bps=prev_rate,
                    delta_bps=None
                    if cur_rate is None or prev_rate is None
                    else cur_rate - prev_rate,
                ),
            ),
            insights=[InsightOut(code=i.code, tone=i.tone, text=i.text) for i in insights],
        )

    async def list_months(self, user: CurrentUser, limit: int) -> ReportListOut:
        today = local_today(utcnow(), user.timezone)
        current = Month.of(today)
        trend = await self._analytics.trends(user, current, limit)
        items = [
            ReportListItem(
                month=p.month,
                title=f"{Month.parse(p.month).name} {Month.parse(p.month).year}",
                is_partial=p.month == str(current),
                income_paise=p.income_paise,
                expenses_paise=p.expenses_paise,
                investments_paise=p.investments_paise,
                savings_paise=p.savings_paise,
                savings_rate_bps=p.savings_rate_bps,
            )
            for p in reversed(trend.months)
        ]
        return ReportListOut(items=items)

    async def _previous_card_spending(
        self, user: CurrentUser, month: Month, previous: MonthFigures
    ) -> int:
        if not _has_activity(previous):
            return 0
        cards = await self._analytics.credit_cards(user, month.previous())
        return cards.spending_paise
