import uuid
from datetime import datetime
from functools import lru_cache
from typing import Annotated
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


@lru_cache
def _valid_timezones() -> frozenset[str]:
    return frozenset(available_timezones())


class MeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str | None
    display_name: str | None
    timezone: str
    base_currency: str
    created_at: datetime


class UpdateMeRequest(BaseModel):
    """Partial update. Omit a field to leave it alone; send `display_name: null` to clear it."""

    model_config = ConfigDict(extra="forbid")

    display_name: DisplayName | None = None
    timezone: str | None = None

    @field_validator("timezone")
    @classmethod
    def _timezone_must_be_iana(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("timezone cannot be null")
        if value not in _valid_timezones():
            raise ValueError("unknown IANA timezone")
        return value
