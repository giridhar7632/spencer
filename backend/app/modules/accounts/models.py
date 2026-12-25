import uuid
from datetime import date

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.shared.sync_columns import SyncColumns


class Account(SyncColumns, Base):
    __tablename__ = "accounts"
    __table_args__ = (
        CheckConstraint("length(name) BETWEEN 1 AND 60", name="name_length"),
        CheckConstraint(
            "type IN ('BANK','CREDIT_CARD','CASH','INVESTMENT','OTHER')", name="type_valid"
        ),
        CheckConstraint(
            "abs(opening_balance_paise) <= 10000000000000", name="opening_balance_range"
        ),
        UniqueConstraint("user_id", "id", name="uq_accounts_user_id_id"),  # target of composite FKs
        Index(
            "ux_accounts_name",
            "user_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_accounts_user_id_server_seq", "user_id", "server_seq"),
    )

    name: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)
    institution: Mapped[str | None] = mapped_column(Text)
    opening_balance_paise: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    # Balances count only ledger entries on/after this date (plan section 7).
    opening_balance_on: Mapped[date | None] = mapped_column(Date)
    is_archived: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    sort_order: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class PaymentMethodDefault(SyncColumns, Base):
    __tablename__ = "payment_method_defaults"
    __table_args__ = (
        CheckConstraint("payment_method IN ('UPI','CARD','CASH')", name="payment_method_valid"),
        ForeignKeyConstraint(
            ["user_id", "account_id"],
            ["app.accounts.user_id", "app.accounts.id"],
            name="fk_payment_method_defaults_user_id_accounts",
        ),
        UniqueConstraint(
            "user_id", "payment_method", name="uq_payment_method_defaults_user_method"
        ),
        Index("ix_payment_method_defaults_user_id_server_seq", "user_id", "server_seq"),
    )

    payment_method: Mapped[str] = mapped_column(Text)
    account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
