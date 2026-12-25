import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CHAR,
    Boolean,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class ImportBatch(Base):
    """One uploaded file and its journey: UPLOADED -> MAPPED -> VALIDATED -> COMMITTED
    -> ROLLED_BACK (or FAILED). Server-only: never synced to the phone."""

    __tablename__ = "import_batches"
    __table_args__ = (
        UniqueConstraint("user_id", "id", name="uq_import_batches_user_id_id"),
        # The same file cannot be committed twice (re-import is allowed after a rollback).
        Index(
            "ux_import_batches_committed_file",
            "user_id",
            "file_sha256",
            unique=True,
            postgresql_where=text("status = 'COMMITTED'"),
        ),
        Index("ix_import_batches_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.users.id", ondelete="CASCADE")
    )
    source: Mapped[str] = mapped_column(Text, server_default=text("'notion_csv'"))
    filename: Mapped[str | None] = mapped_column(Text)
    file_sha256: Mapped[str] = mapped_column(CHAR(64))
    status: Mapped[str] = mapped_column(Text)
    # headers, row counts, sample rows, extra category names from the categories file
    source_meta: Mapped[dict[str, Any]] = mapped_column(JSONB)
    column_mapping: Mapped[dict[str, Any]] = mapped_column(JSONB)
    options: Mapped[dict[str, Any]] = mapped_column(JSONB)
    validation_stats: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=text("now()")
    )
    validated_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    committed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    rolled_back_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))


class ImportRow(Base):
    """One data row of the file, kept verbatim with what the validator decided about it."""

    __tablename__ = "import_rows"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "batch_id"],
            ["app.import_batches.user_id", "app.import_batches.id"],
            name="fk_import_rows_batch",
            ondelete="CASCADE",
        ),
        Index("ix_import_rows_batch_status", "batch_id", "status"),
    )

    batch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    row_number: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    raw: Mapped[list[str]] = mapped_column(JSONB)  # the cells exactly as exported
    parsed: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    fingerprint: Mapped[str] = mapped_column(CHAR(64))
    status: Mapped[str] = mapped_column(Text)
    included: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    errors: Mapped[list[dict[str, str]] | None] = mapped_column(JSONB)
    duplicate_of: Mapped[int | None] = mapped_column(Integer)
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
