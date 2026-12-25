# ruff: noqa: S608
# The SQL below is assembled only from the module-level constants in this file; every value is a
# bound parameter (:user_id, :start, :end), so string formatting cannot inject anything.
"""Read-only reporting queries over the ledger.

Analytics is a read model: it queries `app.transactions` directly with SQL (it never imports
another module's models or repositories, and never writes). Every query counts the same rows:
POSTED, not deleted, within [start, end) on the local calendar date.
"""

import uuid
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_COUNTED = (
    "t.user_id = :user_id AND t.deleted_at IS NULL AND t.status = 'POSTED' "
    "AND t.occurred_on >= :start AND t.occurred_on < :end"
)
# EXPENSE adds to spending, REFUND takes it away.
_NET_SPEND = (
    "SUM(CASE WHEN t.type = 'EXPENSE' THEN t.amount_paise ELSE -t.amount_paise END)::bigint"
)
_SPEND_ROWS = f"{_COUNTED} AND t.type IN ('EXPENSE', 'REFUND')"

FIGURES_SQL = text(
    f"""
    SELECT date_trunc('month', t.occurred_on)::date AS month_start,
           COALESCE(SUM(t.amount_paise) FILTER (WHERE t.type = 'INCOME'), 0)::bigint AS income,
           COALESCE(SUM(t.amount_paise) FILTER (WHERE t.type = 'EXPENSE'), 0)::bigint
               AS expense_gross,
           COALESCE(SUM(t.amount_paise) FILTER (WHERE t.type = 'REFUND'), 0)::bigint AS refunds,
           COALESCE(SUM(t.amount_paise) FILTER (WHERE t.type = 'INVESTMENT'), 0)::bigint
               AS investments
      FROM app.transactions t
     WHERE {_COUNTED}
     GROUP BY 1
    """
)

BY_CATEGORY_SQL = text(
    f"""
    SELECT t.category_id, c.name, c.color, c.icon, c.is_active,
           {_NET_SPEND} AS amount,
           COUNT(*) FILTER (WHERE t.type = 'EXPENSE') AS count
      FROM app.transactions t
      LEFT JOIN app.categories c ON c.user_id = t.user_id AND c.id = t.category_id
     WHERE {_SPEND_ROWS}
     GROUP BY t.category_id, c.name, c.color, c.icon, c.is_active
    """
)

BY_PAYMENT_METHOD_SQL = text(
    f"""
    SELECT COALESCE(t.payment_method, 'UNKNOWN') AS payment_method,
           {_NET_SPEND} AS amount,
           COUNT(*) FILTER (WHERE t.type = 'EXPENSE') AS count
      FROM app.transactions t
     WHERE {_SPEND_ROWS}
     GROUP BY 1
    """
)

# The account an expense was paid from, or the account a refund went back to.
BY_ACCOUNT_SQL = text(
    f"""
    SELECT s.account_id, a.name, a.type, SUM(s.amount)::bigint AS amount,
           SUM(s.is_expense)::bigint AS count
      FROM (
        SELECT CASE WHEN t.type = 'EXPENSE' THEN t.from_account_id ELSE t.to_account_id END
                   AS account_id,
               CASE WHEN t.type = 'EXPENSE' THEN t.amount_paise ELSE -t.amount_paise END
                   AS amount,
               CASE WHEN t.type = 'EXPENSE' THEN 1 ELSE 0 END AS is_expense
          FROM app.transactions t
         WHERE {_SPEND_ROWS}
      ) s
      LEFT JOIN app.accounts a ON a.user_id = :user_id AND a.id = s.account_id
     GROUP BY s.account_id, a.name, a.type
    """
)

CASH_WITHDRAWALS_SQL = text(
    f"""
    SELECT COALESCE(SUM(t.amount_paise), 0)::bigint
      FROM app.transactions t
      JOIN app.accounts f ON f.user_id = t.user_id AND f.id = t.from_account_id
      JOIN app.accounts d ON d.user_id = t.user_id AND d.id = t.to_account_id
     WHERE {_COUNTED} AND t.type = 'TRANSFER' AND f.type = 'BANK' AND d.type = 'CASH'
    """
)

CARD_PAYMENTS_SQL = text(
    f"""
    SELECT t.to_account_id AS account_id, SUM(t.amount_paise)::bigint AS amount
      FROM app.transactions t
      JOIN app.accounts d ON d.user_id = t.user_id AND d.id = t.to_account_id
     WHERE {_COUNTED} AND t.type = 'TRANSFER' AND d.type = 'CREDIT_CARD'
     GROUP BY 1
    """
)

SPEND_DAYS_SQL = text(
    f"""
    SELECT COUNT(DISTINCT t.occurred_on)
      FROM app.transactions t
     WHERE {_COUNTED} AND t.type = 'EXPENSE'
    """
)


class AnalyticsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _rows(self, sql: Any, user_id: uuid.UUID, start: date, end: date) -> list[Any]:
        result = await self._session.execute(sql, {"user_id": user_id, "start": start, "end": end})
        return list(result.mappings().all())

    async def figures_by_month(self, user_id: uuid.UUID, start: date, end: date) -> list[Any]:
        return await self._rows(FIGURES_SQL, user_id, start, end)

    async def spend_by_category(self, user_id: uuid.UUID, start: date, end: date) -> list[Any]:
        return await self._rows(BY_CATEGORY_SQL, user_id, start, end)

    async def spend_by_payment_method(
        self, user_id: uuid.UUID, start: date, end: date
    ) -> list[Any]:
        return await self._rows(BY_PAYMENT_METHOD_SQL, user_id, start, end)

    async def spend_by_account(self, user_id: uuid.UUID, start: date, end: date) -> list[Any]:
        return await self._rows(BY_ACCOUNT_SQL, user_id, start, end)

    async def cash_withdrawals(self, user_id: uuid.UUID, start: date, end: date) -> int:
        result = await self._session.execute(
            CASH_WITHDRAWALS_SQL, {"user_id": user_id, "start": start, "end": end}
        )
        return int(result.scalar_one())

    async def card_payments(self, user_id: uuid.UUID, start: date, end: date) -> list[Any]:
        return await self._rows(CARD_PAYMENTS_SQL, user_id, start, end)

    async def spend_days(self, user_id: uuid.UUID, start: date, end: date) -> int:
        if end <= start:
            return 0
        result = await self._session.execute(
            SPEND_DAYS_SQL, {"user_id": user_id, "start": start, "end": end}
        )
        return int(result.scalar_one())
