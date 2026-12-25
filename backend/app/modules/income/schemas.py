import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class IncomeSourcePut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    default_account_id: uuid.UUID | None = None
    is_active: bool = True


class IncomeSourcePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    default_account_id: uuid.UUID | None = None
    is_active: bool | None = None

    @field_validator("name", "is_active")
    @classmethod
    def _not_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("cannot be null")
        return value


class IncomeSourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    default_account_id: uuid.UUID | None
    is_active: bool
    version: int
    created_at: datetime
    updated_at: datetime
