import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.transactions.schemas import AmountPaise, Description, OccurredOn, PaymentMethod

RuleType = Literal["EXPENSE", "INCOME", "INVESTMENT", "TRANSFER"]
Frequency = Literal["DAILY", "MONTHLY"]
ApprovalMode = Literal["AUTO", "REQUIRE_APPROVAL"]
DayOfMonth = Annotated[int, Field(strict=True, ge=1, le=31)]


class RecurringPut(BaseModel):
    """A whole rule. Leave the account out to use the payment method's default account.

    `next_occurrence_on` is a cache the server computes. A phone that already created the due
    occurrences offline sends its value so the server doesn't create them again.
    """

    model_config = ConfigDict(extra="forbid")

    type: RuleType
    amount_paise: AmountPaise
    description: Description
    category_id: uuid.UUID | None = None
    payment_method: PaymentMethod | None = None
    from_account_id: uuid.UUID | None = None
    to_account_id: uuid.UUID | None = None
    income_source_id: uuid.UUID | None = None
    frequency: Frequency
    day_of_month: DayOfMonth | None = None
    start_on: OccurredOn
    end_on: OccurredOn | None = None
    next_occurrence_on: OccurredOn | None = None
    approval_mode: ApprovalMode = "AUTO"
    is_active: bool = True

    @model_validator(mode="after")
    def _schedule(self) -> "RecurringPut":
        if self.frequency == "MONTHLY" and self.day_of_month is None:
            raise ValueError("a monthly rule needs day_of_month")
        if self.frequency == "DAILY":
            self.day_of_month = None
        if self.end_on is not None and self.end_on < self.start_on:
            raise ValueError("end_on must not be before start_on")
        return self


class RecurringOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: RuleType
    amount_paise: int
    currency: str
    description: str
    category_id: uuid.UUID | None
    payment_method: PaymentMethod | None
    from_account_id: uuid.UUID | None
    to_account_id: uuid.UUID | None
    income_source_id: uuid.UUID | None
    frequency: Frequency
    day_of_month: int | None
    start_on: date
    end_on: date | None
    next_occurrence_on: date
    approval_mode: ApprovalMode
    is_active: bool
    version: int
    created_at: datetime
    updated_at: datetime


class PreviewOut(BaseModel):
    """The next dates the rule will create (none while paused or after end_on)."""

    dates: list[date]
