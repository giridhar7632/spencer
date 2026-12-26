import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.modules.transactions.domain import MAX_AMOUNT_PAISE, TransactionType

PaymentMethod = Literal["UPI", "CARD", "CASH"]
ClientSource = Literal["MANUAL", "VOICE"]
# Strict int: "450" or 450.5 are rejected rather than silently turned into money.
AmountPaise = Annotated[int, Field(strict=True, gt=0, le=MAX_AMOUNT_PAISE)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Notes = Annotated[str, StringConstraints(max_length=2000)]
SearchTerm = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
# Stored and returned in UTC so the same instant always looks the same.
UtcDatetime = Annotated[AwareDatetime, AfterValidator(lambda v: v.astimezone(UTC))]
# Keep dates plausible so typos (year 20255) are caught at the boundary.
OccurredOn = Annotated[date, Field(ge=date(1990, 1, 1), le=date(2100, 12, 31))]

# Fields a PATCH may never set to null (they are required for every type).
_NOT_NULL_ON_PATCH = ("type", "amount_paise", "occurred_on", "description")


class _Common(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_paise: AmountPaise
    occurred_on: OccurredOn
    occurred_at: UtcDatetime | None = None
    description: Description
    notes: Notes | None = None
    trip_id: uuid.UUID | None = None


class TransactionPut(_Common):
    """Full representation for create-or-replace.

    Leave the account out and it is filled from the payment method's default account
    (UPI -> bank, CARD -> credit card, CASH -> cash). Send an account to override it.
    `source` is recorded on creation only; later edits keep the original source.
    """

    type: TransactionType
    category_id: uuid.UUID | None = None
    payment_method: PaymentMethod | None = None
    from_account_id: uuid.UUID | None = None
    to_account_id: uuid.UUID | None = None
    income_source_id: uuid.UUID | None = None
    refund_of_transaction_id: uuid.UUID | None = None
    source: ClientSource = "MANUAL"


class OccurrencePut(_Common):
    """An occurrence of a recurring rule, as a phone that created it offline sends it.

    Its id must be the deterministic occurrence id for (rule, date). The phone also sends status
    changes from approving or skipping it.
    """

    type: TransactionType
    category_id: uuid.UUID | None = None
    payment_method: PaymentMethod | None = None
    from_account_id: uuid.UUID | None = None
    to_account_id: uuid.UUID | None = None
    income_source_id: uuid.UUID | None = None
    recurring_transaction_id: uuid.UUID
    recurrence_occurrence_on: OccurredOn
    status: Literal["POSTED", "PENDING_APPROVAL", "SKIPPED"] = "POSTED"


class TransactionPatch(BaseModel):
    """Partial update. Changing `payment_method` without sending an account re-infers it."""

    model_config = ConfigDict(extra="forbid")

    type: TransactionType | None = None
    amount_paise: AmountPaise | None = None
    occurred_on: OccurredOn | None = None
    occurred_at: UtcDatetime | None = None
    description: Description | None = None
    notes: Notes | None = None
    category_id: uuid.UUID | None = None
    payment_method: PaymentMethod | None = None
    from_account_id: uuid.UUID | None = None
    to_account_id: uuid.UUID | None = None
    income_source_id: uuid.UUID | None = None
    trip_id: uuid.UUID | None = None
    refund_of_transaction_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _required_fields_not_null(self) -> "TransactionPatch":
        for name in _NOT_NULL_ON_PATCH:
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class TransferPut(_Common):
    """Money moving between your own accounts: ATM withdrawals, card bill payments."""

    from_account_id: uuid.UUID
    to_account_id: uuid.UUID
    description: Description = "Transfer"


class IncomePut(_Common):
    to_account_id: uuid.UUID | None = None
    income_source_id: uuid.UUID | None = None
    payment_method: PaymentMethod | None = None
    description: Description = "Income"


class InvestmentPut(_Common):
    to_account_id: uuid.UUID  # the INVESTMENT account
    from_account_id: uuid.UUID | None = None
    payment_method: PaymentMethod | None = None
    category_id: uuid.UUID | None = None
    description: Description = "Investment"


class RefundPut(_Common):
    """Refund of one expense. Category, payment method and account default to the original's."""

    category_id: uuid.UUID | None = None
    payment_method: PaymentMethod | None = None
    to_account_id: uuid.UUID | None = None
    description: Description = "Refund"


class TransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: TransactionType
    status: str
    amount_paise: int
    currency: str
    occurred_on: date
    occurred_at: datetime | None
    description: str
    notes: str | None
    category_id: uuid.UUID | None
    payment_method: PaymentMethod | None
    from_account_id: uuid.UUID | None
    to_account_id: uuid.UUID | None
    income_source_id: uuid.UUID | None
    trip_id: uuid.UUID | None
    refund_of_transaction_id: uuid.UUID | None
    recurring_transaction_id: uuid.UUID | None
    source: str
    version: int
    created_at: datetime
    updated_at: datetime


class TransactionPage(BaseModel):
    items: list[TransactionOut]
    next_cursor: str | None


class TransactionFilters(BaseModel):
    """Query parameters for GET /transactions (unknown parameters are rejected)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    date_from: date | None = Field(default=None, alias="from")
    date_to: date | None = Field(default=None, alias="to")
    type: TransactionType | None = None
    category_id: uuid.UUID | None = None
    account_id: uuid.UUID | None = None
    trip_id: uuid.UUID | None = None
    payment_method: PaymentMethod | None = None
    source: Literal["MANUAL", "VOICE", "RECURRING", "NOTION_IMPORT"] | None = None
    status: Literal["POSTED", "PENDING_APPROVAL", "SKIPPED"] = "POSTED"
    q: SearchTerm | None = None
    limit: Annotated[int, Field(ge=1, le=200)] = 50
    cursor: Annotated[str, StringConstraints(max_length=200)] | None = None

    @model_validator(mode="after")
    def _range(self) -> "TransactionFilters":
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("from must not be after to")
        return self


class AccountBalance(BaseModel):
    account_id: uuid.UUID
    name: str
    type: str
    is_archived: bool
    opening_balance_paise: int
    opening_balance_on: date | None
    balance_paise: int


class BalancesOut(BaseModel):
    as_of: date | None
    accounts: list[AccountBalance]
