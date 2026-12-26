"""Wire format of /sync/push and /sync/pull (plan section 8)."""

import uuid
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

# Synced entities, by the names the phone's outbox uses.
EntityName = Literal[
    "account",
    "payment_method_default",
    "category",
    "trip",
    "income_source",
    "recurring_transaction",
    "transaction",
]

MAX_OPS_PER_PUSH = 200


class PushOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op_id: uuid.UUID
    entity: EntityName
    entity_id: uuid.UUID
    kind: Literal["upsert", "delete"]
    # The record version the change was made on top of; 0 = created offline.
    base_version: Annotated[int, Field(ge=0)]
    client_updated_at: AwareDatetime
    # The full record for an upsert. Ignored for a delete.
    data: dict[str, Any] | None = None


class PushIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: Annotated[str, Field(min_length=1, max_length=100)]
    operations: Annotated[list[PushOperation], Field(max_length=MAX_OPS_PER_PUSH)]


class OpError(BaseModel):
    code: str
    retryable: bool
    detail: str | None = None
    existing_id: str | None = None


class OpResult(BaseModel):
    op_id: uuid.UUID
    status: Literal["applied", "duplicate", "conflict_resolved", "rejected"]
    version: int | None = None
    server_seq: int | None = None
    winner: Literal["server", "client"] | None = None
    # The canonical record after a conflict, so the client can overwrite its copy.
    record: dict[str, Any] | None = None
    error: OpError | None = None


class PushOut(BaseModel):
    results: list[OpResult]


class Change(BaseModel):
    entity: EntityName
    server_seq: int
    # The full record; a tombstone has `deleted_at` set.
    record: dict[str, Any]


class PullOut(BaseModel):
    changes: list[Change]
    next_cursor: int
    has_more: bool
