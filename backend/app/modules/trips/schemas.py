import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator, model_validator

from app.modules.trips.domain import dates_are_ordered

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Notes = Annotated[str, StringConstraints(max_length=2000)]


class TripPut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    start_on: date | None = None
    end_on: date | None = None
    notes: Notes | None = None

    @model_validator(mode="after")
    def _ordered(self) -> "TripPut":
        if not dates_are_ordered(self.start_on, self.end_on):
            raise ValueError("end_on must not be before start_on")
        return self


class TripPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    start_on: date | None = None
    end_on: date | None = None
    notes: Notes | None = None

    @field_validator("name")
    @classmethod
    def _not_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("cannot be null")
        return value


class TripOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    start_on: date | None
    end_on: date | None
    notes: str | None
    version: int
    created_at: datetime
    updated_at: datetime
