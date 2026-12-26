import uuid
from datetime import date

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    Date,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.shared.sync_columns import SyncColumns


def _same_user_fk(column: str, table: str, name: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["user_id", column], [f"app.{table}.user_id", f"app.{table}.id"], name=name
    )


class RecurringTransaction(SyncColumns, Base):
    """A rule that creates transactions on a schedule (salary, SIP, EMI). CHECKs live in 0007."""

    __tablename__ = "recurring_transactions"
    __table_args__ = (
        UniqueConstraint("user_id", "id", name="uq_recurring_transactions_user_id_id"),
        _same_user_fk("category_id", "categories", "fk_recurring_category"),
        _same_user_fk("from_account_id", "accounts", "fk_recurring_from_account"),
        _same_user_fk("to_account_id", "accounts", "fk_recurring_to_account"),
        _same_user_fk("income_source_id", "income_sources", "fk_recurring_income_source"),
        Index("ix_recurring_transactions_user_id_server_seq", "user_id", "server_seq"),
        Index(
            "ix_recurring_transactions_due",
            "next_occurrence_on",
            postgresql_where=text("is_active AND deleted_at IS NULL"),
        ),
    )

    type: Mapped[str] = mapped_column(Text)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(CHAR(3), server_default=text("'INR'"))
    description: Mapped[str] = mapped_column(Text)
    category_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    payment_method: Mapped[str | None] = mapped_column(Text)
    from_account_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    to_account_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    income_source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    frequency: Mapped[str] = mapped_column(Text)
    day_of_month: Mapped[int | None] = mapped_column(SmallInteger)
    start_on: Mapped[date] = mapped_column(Date)
    end_on: Mapped[date | None] = mapped_column(Date)
    # A cache of the next date, always recomputed from the anchor (never from the previous date).
    next_occurrence_on: Mapped[date] = mapped_column(Date)
    approval_mode: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
