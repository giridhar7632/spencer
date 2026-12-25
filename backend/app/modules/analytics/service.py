"""Analytics over the ledger. Every figure is computed on request; nothing is stored."""

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import user_transaction
from app.modules.analytics.definitions import (
    MonthFigures,
    change,
    share_bps,
)
from app.modules.analytics.periods import Month
from app.modules.analytics.repository import AnalyticsRepository
from app.modules.analytics.schemas import (
    AccountBalanceLine,
    AccountsOut,
    AccountSpend,
    CardLine,
    CashOut,
    CategoriesOut,
    CategoryChange,
    CategorySpend,
    ChangeOut,
    CompareOut,
    CreditCardsOut,
    PaymentMethodsOut,
    PaymentMethodSpend,
    RateChangeOut,
    SummaryOut,
    TrendPoint,
    TrendsOut,
)
from app.modules.transactions.service import TransactionService
from app.modules.users.service import CurrentUser

UNCATEGORISED = "Uncategorised"
NO_ACCOUNT = "No account"


def summary_of(month: Month, figures: MonthFigures) -> SummaryOut:
    return SummaryOut(
        month=str(month),
        income_paise=figures.income,
        expenses_paise=figures.expenses,
        expense_gross_paise=figures.expense_gross,
        refunds_paise=figures.refunds,
        investments_paise=figures.investments,
        savings_paise=figures.savings,
        savings_rate_bps=figures.savings_rate_bps,
        net_cash_flow_paise=figures.net_cash_flow,
    )


def change_out(current: int, previous: int) -> ChangeOut:
    c = change(current, previous)
    return ChangeOut(
        current_paise=c.current, previous_paise=c.previous, delta_paise=c.delta, pct_bps=c.pct_bps
    )


def _by_amount(item: Any) -> tuple[int, str]:
    return (-item.amount_paise, item.name.lower())


@dataclass(frozen=True)
class MonthSnapshot:
    """Everything the monthly report needs, read in one database transaction."""

    month: Month
    figures: MonthFigures
    previous: MonthFigures
    categories: CategoriesOut
    previous_categories: CategoriesOut
    payment_methods: PaymentMethodsOut
    cash: CashOut
    cards: CreditCardsOut
    spend_days: int


class AnalyticsService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = AnalyticsRepository(session)
        self._ledger = TransactionService(session)

    # ---- public API (each opens its own transaction) --------------------------------------

    async def summary(self, user: CurrentUser, month: Month) -> SummaryOut:
        async with user_transaction(self._session, user.id):
            return summary_of(month, await self._figures(user.id, month))

    async def categories(self, user: CurrentUser, date_from: date, date_to: date) -> CategoriesOut:
        async with user_transaction(self._session, user.id):
            return await self._categories(user.id, date_from, date_to)

    async def payment_methods(self, user: CurrentUser, month: Month) -> PaymentMethodsOut:
        async with user_transaction(self._session, user.id):
            return await self._payment_methods(user.id, month)

    async def accounts(self, user: CurrentUser, month: Month) -> AccountsOut:
        async with user_transaction(self._session, user.id):
            rows = await self._repo.spend_by_account(user.id, month.start, month.end)
        total = sum(int(r["amount"]) for r in rows)
        items = [
            AccountSpend(
                account_id=r["account_id"],
                name=r["name"] or NO_ACCOUNT,
                type=r["type"],
                amount_paise=int(r["amount"]),
                count=int(r["count"]),
                share_bps=share_bps(int(r["amount"]), total),
            )
            for r in rows
        ]
        return AccountsOut(month=str(month), total_paise=total, items=sorted(items, key=_by_amount))

    async def trends(self, user: CurrentUser, last: Month, count: int) -> TrendsOut:
        first = last.minus(count - 1)
        async with user_transaction(self._session, user.id):
            rows = await self._repo.figures_by_month(user.id, first.start, last.end)
        by_start = {r["month_start"]: _figures(r) for r in rows}
        points = []
        month = first
        for _ in range(count):  # zero-filled: months without activity still appear
            f = by_start.get(month.start, MonthFigures())
            points.append(
                TrendPoint(
                    month=str(month),
                    income_paise=f.income,
                    expenses_paise=f.expenses,
                    investments_paise=f.investments,
                    savings_paise=f.savings,
                    savings_rate_bps=f.savings_rate_bps,
                    net_cash_flow_paise=f.net_cash_flow,
                )
            )
            month = month.next()
        return TrendsOut(months=points)

    async def cash(self, user: CurrentUser, month: Month) -> CashOut:
        async with user_transaction(self._session, user.id):
            return await self._cash(user.id, month)

    async def credit_cards(self, user: CurrentUser, month: Month) -> CreditCardsOut:
        async with user_transaction(self._session, user.id):
            return await self._cards(user.id, month)

    async def compare(self, user: CurrentUser, month: Month) -> CompareOut:
        async with user_transaction(self._session, user.id):
            current = await self._figures(user.id, month)
            previous = await self._figures(user.id, month.previous())
            now = await self._categories(user.id, month.start, month.last_day)
            before = await self._categories(
                user.id, month.previous().start, month.previous().last_day
            )
        return compare_of(month, current, previous, now, before)

    async def month_snapshot(
        self, user: CurrentUser, month: Month, spend_window_end: date
    ) -> MonthSnapshot:
        """One consistent read for the monthly report."""
        async with user_transaction(self._session, user.id):
            previous_month = month.previous()
            return MonthSnapshot(
                month=month,
                figures=await self._figures(user.id, month),
                previous=await self._figures(user.id, previous_month),
                categories=await self._categories(user.id, month.start, month.last_day),
                previous_categories=await self._categories(
                    user.id, previous_month.start, previous_month.last_day
                ),
                payment_methods=await self._payment_methods(user.id, month),
                cash=await self._cash(user.id, month),
                cards=await self._cards(user.id, month),
                spend_days=await self._repo.spend_days(user.id, month.start, spend_window_end),
            )

    # ---- queries inside an open transaction -----------------------------------------------

    async def _figures(self, user_id: uuid.UUID, month: Month) -> MonthFigures:
        rows = await self._repo.figures_by_month(user_id, month.start, month.end)
        return _figures(rows[0]) if rows else MonthFigures()

    async def _categories(
        self, user_id: uuid.UUID, date_from: date, date_to: date
    ) -> CategoriesOut:
        # date_to is inclusive in the API; queries use an exclusive end.
        end = date.fromordinal(date_to.toordinal() + 1)
        rows = await self._repo.spend_by_category(user_id, date_from, end)
        total = sum(int(r["amount"]) for r in rows)
        items = [
            CategorySpend(
                category_id=r["category_id"],
                name=r["name"] or UNCATEGORISED,
                color=r["color"],
                icon=r["icon"],
                is_active=r["is_active"] if r["is_active"] is not None else True,
                amount_paise=int(r["amount"]),
                count=int(r["count"]),
                share_bps=share_bps(int(r["amount"]), total),
            )
            for r in rows
        ]
        return CategoriesOut(
            date_from=date_from,
            date_to=date_to,
            total_paise=total,
            items=sorted(items, key=_by_amount),
        )

    async def _payment_methods(self, user_id: uuid.UUID, month: Month) -> PaymentMethodsOut:
        rows = await self._repo.spend_by_payment_method(user_id, month.start, month.end)
        total = sum(int(r["amount"]) for r in rows)
        items = [
            PaymentMethodSpend(
                payment_method=r["payment_method"],
                amount_paise=int(r["amount"]),
                count=int(r["count"]),
                share_bps=share_bps(int(r["amount"]), total),
            )
            for r in rows
        ]
        items.sort(key=lambda i: (-i.amount_paise, i.payment_method))
        return PaymentMethodsOut(month=str(month), total_paise=total, items=items)

    async def _month_end_balances(self, user_id: uuid.UUID, month: Month) -> list[dict[str, Any]]:
        return await self._ledger.balances_in_transaction(user_id, month.last_day)

    async def _cash(self, user_id: uuid.UUID, month: Month) -> CashOut:
        accounts = await self._repo.spend_by_account(user_id, month.start, month.end)
        balances = [
            b for b in await self._month_end_balances(user_id, month) if b["type"] == "CASH"
        ]
        return CashOut(
            month=str(month),
            withdrawals_paise=await self._repo.cash_withdrawals(user_id, month.start, month.end),
            spending_paise=sum(int(r["amount"]) for r in accounts if r["type"] == "CASH"),
            remaining_paise=sum(int(b["balance_paise"]) for b in balances),
            accounts=[
                AccountBalanceLine(
                    account_id=b["account_id"], name=b["name"], balance_paise=b["balance_paise"]
                )
                for b in balances
            ],
        )

    async def _cards(self, user_id: uuid.UUID, month: Month) -> CreditCardsOut:
        spend = {
            r["account_id"]: int(r["amount"])
            for r in await self._repo.spend_by_account(user_id, month.start, month.end)
            if r["type"] == "CREDIT_CARD"
        }
        paid = {
            r["account_id"]: int(r["amount"])
            for r in await self._repo.card_payments(user_id, month.start, month.end)
        }
        balances = [
            b for b in await self._month_end_balances(user_id, month) if b["type"] == "CREDIT_CARD"
        ]
        cards = [
            CardLine(
                account_id=b["account_id"],
                name=b["name"],
                spending_paise=spend.get(b["account_id"], 0),
                bill_payments_paise=paid.get(b["account_id"], 0),
                balance_paise=b["balance_paise"],
            )
            for b in balances
        ]
        return CreditCardsOut(
            month=str(month),
            spending_paise=sum(c.spending_paise for c in cards),
            bill_payments_paise=sum(c.bill_payments_paise for c in cards),
            outstanding_paise=sum(-c.balance_paise for c in cards if c.balance_paise < 0),
            cards=cards,
        )


def _figures(row: Any) -> MonthFigures:
    return MonthFigures(
        income=int(row["income"]),
        expense_gross=int(row["expense_gross"]),
        refunds=int(row["refunds"]),
        investments=int(row["investments"]),
    )


def compare_of(
    month: Month,
    current: MonthFigures,
    previous: MonthFigures,
    now: CategoriesOut,
    before: CategoriesOut,
) -> CompareOut:
    previous_by_id = {c.category_id: c for c in before.items}
    current_by_id = {c.category_id: c for c in now.items}
    categories = []
    for category_id in current_by_id.keys() | previous_by_id.keys():
        cur, prev = current_by_id.get(category_id), previous_by_id.get(category_id)
        c = change(cur.amount_paise if cur else 0, prev.amount_paise if prev else 0)
        categories.append(
            CategoryChange(
                category_id=category_id,
                name=(cur or prev).name,  # type: ignore[union-attr]
                current_paise=c.current,
                previous_paise=c.previous,
                delta_paise=c.delta,
                pct_bps=c.pct_bps,
            )
        )
    categories.sort(key=lambda x: (-abs(x.delta_paise), x.name.lower()))
    cur_rate, prev_rate = current.savings_rate_bps, previous.savings_rate_bps
    return CompareOut(
        month=str(month),
        previous_month=str(month.previous()),
        income=change_out(current.income, previous.income),
        expenses=change_out(current.expenses, previous.expenses),
        investments=change_out(current.investments, previous.investments),
        savings=change_out(current.savings, previous.savings),
        net_cash_flow=change_out(current.net_cash_flow, previous.net_cash_flow),
        savings_rate=RateChangeOut(
            current_bps=cur_rate,
            previous_bps=prev_rate,
            delta_bps=None if cur_rate is None or prev_rate is None else cur_rate - prev_rate,
        ),
        categories=categories,
    )
