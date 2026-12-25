import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel


class SummaryOut(BaseModel):
    month: str
    income_paise: int
    expenses_paise: int  # expense_gross - refunds
    expense_gross_paise: int
    refunds_paise: int
    investments_paise: int
    savings_paise: int  # income - expenses
    savings_rate_bps: int | None  # savings / income; null when income is 0
    net_cash_flow_paise: int  # income - expenses - investments


class CategorySpend(BaseModel):
    category_id: uuid.UUID | None  # null: imported rows without a category
    name: str
    color: str | None
    icon: str | None
    is_active: bool
    amount_paise: int
    count: int  # number of expenses (refunds are not counted)
    share_bps: int | None  # share of total spending; null when the total is not positive


class CategoriesOut(BaseModel):
    date_from: date
    date_to: date
    total_paise: int
    items: list[CategorySpend]


class PaymentMethodSpend(BaseModel):
    payment_method: Literal["UPI", "CARD", "CASH", "UNKNOWN"]
    amount_paise: int
    count: int
    share_bps: int | None


class PaymentMethodsOut(BaseModel):
    month: str
    total_paise: int
    items: list[PaymentMethodSpend]


class AccountSpend(BaseModel):
    account_id: uuid.UUID | None  # null: imported rows without an account
    name: str
    type: str | None
    amount_paise: int
    count: int
    share_bps: int | None


class AccountsOut(BaseModel):
    month: str
    total_paise: int
    items: list[AccountSpend]


class TrendPoint(BaseModel):
    month: str
    income_paise: int
    expenses_paise: int
    investments_paise: int
    savings_paise: int
    savings_rate_bps: int | None
    net_cash_flow_paise: int


class TrendsOut(BaseModel):
    months: list[TrendPoint]


class AccountBalanceLine(BaseModel):
    account_id: uuid.UUID
    name: str
    balance_paise: int


class CashOut(BaseModel):
    month: str
    withdrawals_paise: int  # bank -> cash transfers
    spending_paise: int  # net spending paid in cash
    remaining_paise: int  # cash balance at the end of the month
    accounts: list[AccountBalanceLine]


class CardLine(BaseModel):
    account_id: uuid.UUID
    name: str
    spending_paise: int
    bill_payments_paise: int
    balance_paise: int  # negative = owed


class CreditCardsOut(BaseModel):
    month: str
    spending_paise: int
    bill_payments_paise: int
    outstanding_paise: int  # what is owed across cards at month end (positive)
    cards: list[CardLine]


class ChangeOut(BaseModel):
    current_paise: int
    previous_paise: int
    delta_paise: int
    pct_bps: int | None  # null when the previous value is 0


class RateChangeOut(BaseModel):
    current_bps: int | None
    previous_bps: int | None
    delta_bps: int | None


class CategoryChange(BaseModel):
    category_id: uuid.UUID | None
    name: str
    current_paise: int
    previous_paise: int
    delta_paise: int
    pct_bps: int | None


class CompareOut(BaseModel):
    month: str
    previous_month: str
    income: ChangeOut
    expenses: ChangeOut
    investments: ChangeOut
    savings: ChangeOut
    net_cash_flow: ChangeOut
    savings_rate: RateChangeOut
    categories: list[CategoryChange]
