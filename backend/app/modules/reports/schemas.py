from typing import Literal

from pydantic import BaseModel

from app.modules.analytics.schemas import (
    CategorySpend,
    ChangeOut,
    PaymentMethodSpend,
    RateChangeOut,
    SummaryOut,
)


class InsightOut(BaseModel):
    code: str  # stable identifier, e.g. CATEGORY_UP (clients may pick an icon from it)
    tone: Literal["positive", "neutral", "attention"]
    text: str


class ReportChanges(BaseModel):
    previous_month: str
    income: ChangeOut
    expenses: ChangeOut
    investments: ChangeOut
    savings: ChangeOut
    savings_rate: RateChangeOut


class ReportCash(BaseModel):
    withdrawals_paise: int
    spending_paise: int
    remaining_paise: int


class ReportCards(BaseModel):
    spending_paise: int
    bill_payments_paise: int
    outstanding_paise: int


class MonthlyReportOut(BaseModel):
    month: str
    title: str  # e.g. "August 2026"
    is_partial: bool  # the month has not finished yet (local time)
    days_counted: int
    summary: SummaryOut
    top_categories: list[CategorySpend]
    payment_methods: list[PaymentMethodSpend]
    cash: ReportCash
    credit_cards: ReportCards
    changes: ReportChanges
    insights: list[InsightOut]


class ReportListItem(BaseModel):
    month: str
    title: str
    is_partial: bool
    income_paise: int
    expenses_paise: int
    investments_paise: int
    savings_paise: int
    savings_rate_bps: int | None


class ReportListOut(BaseModel):
    items: list[ReportListItem]
