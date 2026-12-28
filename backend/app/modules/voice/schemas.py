"""The LLM contract (ProposedTxn, VoiceExtraction) and the API's request and response."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator

TRANSCRIPT_MAX = 2000

# ---- what the model must return (also the structured-output JSON schema) -------------------


class ProposedTxn(BaseModel):
    type: Literal["EXPENSE", "INCOME", "REFUND"]
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)  # rupees as spoken
    description: str = Field(max_length=80)
    category: str | None  # one of the provided names, else null
    payment_method: Literal["UPI", "CARD", "CASH"] | None
    occurred_on: date  # resolved relative to the provided `today`
    confidence: float = Field(ge=0, le=1)


class VoiceExtraction(BaseModel):
    # No length limit here: a long note is cut to enrich.MAX_PROPOSALS with a note, not refused.
    transactions: list[ProposedTxn]
    unparsed_fragments: list[str]  # sounded financial but could not be extracted


# ---- API ---------------------------------------------------------------------------------


class VoiceExtractIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transcript: str = Field(min_length=1, max_length=TRANSCRIPT_MAX)
    today: date
    timezone: str = Field(max_length=64)

    @field_validator("transcript")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("transcript is empty")
        return value.strip()

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("unknown timezone") from exc
        return value


ProposalFlag = Literal[
    "needs_category",  # the spoken category isn't one of yours; pick one
    "date_adjusted",  # the date was outside the last 60 days, so it became today
    "method_inferred",  # no method was spoken; your last-used one (or the default) was used
    "possible_duplicate",  # a similar entry with the same amount exists in the last 2 days
    "needs_refund_target",  # a refund with no matching expense to refund
]


class VoiceProposal(BaseModel):
    type: Literal["EXPENSE", "INCOME", "REFUND"]
    amount_paise: int
    description: str
    category_id: uuid.UUID | None
    category_name: str | None
    payment_method: Literal["UPI", "CARD", "CASH"] | None
    account_id: uuid.UUID | None
    occurred_on: date
    confidence: float
    refund_of_transaction_id: uuid.UUID | None = None
    duplicate_of: uuid.UUID | None = None
    flags: list[ProposalFlag] = Field(default_factory=list)


class VoiceExtractOut(BaseModel):
    proposals: list[VoiceProposal]
    unparsed_fragments: list[str]
    quota_remaining: int
