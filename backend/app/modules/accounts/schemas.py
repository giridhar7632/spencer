import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.modules.accounts.domain import MAX_OPENING_BALANCE_PAISE

AccountType = Literal["BANK", "CREDIT_CARD", "CASH", "INVESTMENT", "OTHER"]
PaymentMethod = Literal["UPI", "CARD", "CASH"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Institution = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
# Strict int: "123" or 12.5 are rejected rather than silently coerced into money.
Paise = Annotated[
    int, Field(strict=True, ge=-MAX_OPENING_BALANCE_PAISE, le=MAX_OPENING_BALANCE_PAISE)
]
SortOrder = Annotated[int, Field(strict=True, ge=0, le=10_000)]


class AccountPut(BaseModel):
    """Full representation. The id comes from the URL."""

    model_config = ConfigDict(extra="forbid")

    name: Name
    type: AccountType
    institution: Institution | None = None
    opening_balance_paise: Paise = 0
    opening_balance_on: date | None = None
    is_archived: bool = False
    sort_order: SortOrder = 0


class AccountPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    type: AccountType | None = None
    institution: Institution | None = None
    opening_balance_paise: Paise | None = None
    opening_balance_on: date | None = None
    is_archived: bool | None = None
    sort_order: SortOrder | None = None

    @field_validator("name", "type", "opening_balance_paise", "is_archived", "sort_order")
    @classmethod
    def _not_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("cannot be null")
        return value


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    type: AccountType
    institution: str | None
    opening_balance_paise: int
    opening_balance_on: date | None
    is_archived: bool
    sort_order: int
    version: int
    created_at: datetime
    updated_at: datetime


class PaymentDefaultItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payment_method: PaymentMethod
    account_id: uuid.UUID
    # Only used when this method has no default yet; lets an offline client choose the id.
    id: uuid.UUID | None = None


class PaymentDefaultsPut(BaseModel):
    """Changes the listed methods only; methods left out keep their current default."""

    model_config = ConfigDict(extra="forbid")

    defaults: Annotated[list[PaymentDefaultItem], Field(min_length=1, max_length=3)]

    @field_validator("defaults")
    @classmethod
    def _one_per_method(cls, items: list[PaymentDefaultItem]) -> list[PaymentDefaultItem]:
        methods = [i.payment_method for i in items]
        if len(set(methods)) != len(methods):
            raise ValueError("each payment_method may appear once")
        return items


class PaymentDefaultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    payment_method: PaymentMethod
    account_id: uuid.UUID
    version: int
    updated_at: datetime


class PaymentDefaultsOut(BaseModel):
    defaults: list[PaymentDefaultOut]
