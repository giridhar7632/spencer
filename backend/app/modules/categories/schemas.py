import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

CategoryKind = Literal["EXPENSE", "INVESTMENT"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Icon = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
HexColor = Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")]
SortOrder = Annotated[int, Field(strict=True, ge=0, le=10_000)]


class CategoryPut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    kind: CategoryKind
    icon: Icon | None = None
    color: HexColor | None = None
    is_active: bool = True
    sort_order: SortOrder | None = None


class CategoryPatch(BaseModel):
    """`kind` is deliberately absent: changing it would reclassify existing transactions."""

    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    icon: Icon | None = None
    color: HexColor | None = None
    is_active: bool | None = None
    sort_order: SortOrder | None = None

    @field_validator("name", "is_active")
    @classmethod
    def _not_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("cannot be null")
        return value


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    kind: CategoryKind
    icon: str | None
    color: str | None
    is_active: bool
    sort_order: int | None
    version: int
    created_at: datetime
    updated_at: datetime
