import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.shared.sync_columns import SyncColumns


class IncomeSource(SyncColumns, Base):
    __tablename__ = "income_sources"
    __table_args__ = (
        CheckConstraint("length(name) BETWEEN 1 AND 60", name="name_length"),
        ForeignKeyConstraint(
            ["user_id", "default_account_id"],
            ["app.accounts.user_id", "app.accounts.id"],
            name="fk_income_sources_user_id_accounts",
        ),
        UniqueConstraint("user_id", "id", name="uq_income_sources_user_id_id"),
        Index(
            "ux_income_sources_name",
            "user_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_income_sources_user_id_server_seq", "user_id", "server_seq"),
    )

    name: Mapped[str] = mapped_column(Text)
    default_account_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
