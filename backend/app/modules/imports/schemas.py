import uuid
from datetime import datetime
from functools import lru_cache
from typing import Annotated, Any, Literal
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Target = Literal[
    "occurred_on",
    "description",
    "amount",
    "category",
    "notes",
    "created_at",
    "payment_method",
    "trip",
]
CategoryName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
BatchStatus = Literal["UPLOADED", "MAPPED", "VALIDATED", "COMMITTED", "ROLLED_BACK", "FAILED"]
RowStatus = Literal["PENDING", "VALID", "INVALID", "LIKELY_DUPLICATE", "POSSIBLE_DUPLICATE"]


@lru_cache
def _timezones() -> frozenset[str]:
    return frozenset(available_timezones())


class PaymentAccounts(BaseModel):
    """The account each payment method's historical rows are booked against."""

    model_config = ConfigDict(extra="forbid")

    UPI: uuid.UUID | None = None
    CARD: uuid.UUID | None = None
    CASH: uuid.UUID | None = None


class InvestmentOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True  # rows in these categories become INVESTMENT transactions
    category_names: Annotated[list[CategoryName], Field(max_length=20)] = ["Investment"]
    account_id: uuid.UUID | None = None  # the INVESTMENT account they go into


class ImportOptionsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payment_accounts: PaymentAccounts = PaymentAccounts()
    investment: InvestmentOptions = InvestmentOptions()
    timezone: str = "Asia/Kolkata"  # how to read Notion's "Created" times
    inactive_categories: Annotated[list[CategoryName], Field(max_length=50)] = ["Flat", "Home"]

    @field_validator("timezone")
    @classmethod
    def _iana(cls, value: str) -> str:
        if value not in _timezones():
            raise ValueError("unknown IANA timezone")
        return value


class MappingPut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mapping: dict[Target, Annotated[str, StringConstraints(max_length=200)] | None]
    options: ImportOptionsIn


class ImportBatchOut(BaseModel):
    id: uuid.UUID
    status: BatchStatus
    filename: str | None
    file_sha256: str
    headers: list[str]
    row_count: int
    sample: list[dict[str, str]]  # the first rows, column -> value, to help with mapping
    column_mapping: dict[str, str | None]
    options: dict[str, Any]
    preview: dict[str, Any] | None  # set by validate
    summary: dict[str, Any] | None  # set by commit / rollback / failure
    created_at: datetime
    validated_at: datetime | None
    committed_at: datetime | None
    rolled_back_at: datetime | None


class ImportBatchListItem(BaseModel):
    id: uuid.UUID
    status: BatchStatus
    filename: str | None
    row_count: int
    imported: int | None
    created_at: datetime
    committed_at: datetime | None
    rolled_back_at: datetime | None


class ImportBatchList(BaseModel):
    items: list[ImportBatchListItem]


class RowErrorOut(BaseModel):
    code: str
    field: str
    message: str


class ImportRowOut(BaseModel):
    row_number: int
    status: RowStatus
    included: bool
    raw: dict[str, str]
    parsed: dict[str, Any] | None
    errors: list[RowErrorOut]
    duplicate_of: int | None
    transaction_id: uuid.UUID | None


class ImportRowsPage(BaseModel):
    items: list[ImportRowOut]
    next_after: int | None  # pass as `after` for the next page


class RowPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    included: bool
