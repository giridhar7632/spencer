import uuid
from datetime import date, datetime

from sqlalchemy import (
    CHAR,
    BigInteger,
    Date,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.shared.sync_columns import SyncColumns


def _same_user_fk(column: str, table: str, name: str) -> ForeignKeyConstraint:
    """Composite FK: the referenced row must belong to the same user (database-level isolation)."""
    return ForeignKeyConstraint(
        ["user_id", column], [f"app.{table}.user_id", f"app.{table}.id"], name=name
    )


class Transaction(SyncColumns, Base):
    """One financial event. The source of truth for every balance and report.

    The CHECK constraints are defined in migration 0004 (and mirrored by `domain.validate_shape`);
    they are not repeated here because Alembic does not compare them.
    """

    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint("user_id", "id", name="uq_transactions_user_id_id"),
        _same_user_fk("category_id", "categories", "fk_transactions_category"),
        _same_user_fk("from_account_id", "accounts", "fk_transactions_from_account"),
        _same_user_fk("to_account_id", "accounts", "fk_transactions_to_account"),
        _same_user_fk("trip_id", "trips", "fk_transactions_trip"),
        _same_user_fk("income_source_id", "income_sources", "fk_transactions_income_source"),
        _same_user_fk("refund_of_transaction_id", "transactions", "fk_transactions_refund_of"),
        _same_user_fk("import_batch_id", "import_batches", "fk_transactions_import_batch"),
        _same_user_fk(
            "recurring_transaction_id", "recurring_transactions", "fk_transactions_recurring"
        ),
        Index(
            "ix_transactions_user_date",
            "user_id",
            "occurred_on",
            "id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "ix_transactions_user_category_date",
            "user_id",
            "category_id",
            "occurred_on",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_transactions_user_id_server_seq", "user_id", "server_seq"),
        Index(
            "ix_transactions_refund_of",
            "refund_of_transaction_id",
            postgresql_where=text("refund_of_transaction_id IS NOT NULL"),
        ),
        Index(
            "ux_transactions_occurrence",
            "recurring_transaction_id",
            "recurrence_occurrence_on",
            unique=True,
            postgresql_where=text("recurring_transaction_id IS NOT NULL"),
        ),
        Index(
            "ix_transactions_import_batch",
            "import_batch_id",
            postgresql_where=text("import_batch_id IS NOT NULL"),
        ),
    )

    type: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'POSTED'"))
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(CHAR(3), server_default=text("'INR'"))
    # The user's calendar date. Monthly reports group by this, never by a UTC timestamp.
    occurred_on: Mapped[date] = mapped_column(Date)
    occurred_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    description: Mapped[str] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    category_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    payment_method: Mapped[str | None] = mapped_column(Text)
    from_account_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    to_account_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    income_source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    trip_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    refund_of_transaction_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    # The rule an occurrence came from, and the scheduled date (unique per rule).
    recurring_transaction_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    recurrence_occurrence_on: Mapped[date | None] = mapped_column(Date)
    source: Mapped[str] = mapped_column(Text)
    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    import_row_number: Mapped[int | None] = mapped_column(Integer)
