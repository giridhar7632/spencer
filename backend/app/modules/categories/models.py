import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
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


class Category(SyncColumns, Base):
    __tablename__ = "categories"
    __table_args__ = (
        CheckConstraint("length(name) BETWEEN 1 AND 60", name="name_length"),
        CheckConstraint("kind IN ('EXPENSE','INVESTMENT')", name="kind_valid"),
        CheckConstraint("icon IS NULL OR length(icon) BETWEEN 1 AND 40", name="icon_length"),
        CheckConstraint("color IS NULL OR color ~ '^#[0-9A-Fa-f]{6}$'", name="color_format"),
        ForeignKeyConstraint(
            ["user_id", "parent_id"],
            ["app.categories.user_id", "app.categories.id"],
            name="fk_categories_user_id_categories",
        ),
        UniqueConstraint("user_id", "id", name="uq_categories_user_id_id"),
        Index(
            "ux_categories_name",
            "user_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_categories_user_id_server_seq", "user_id", "server_seq"),
    )

    name: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    # Subcategories are not exposed in MVP 1; the column exists so adding them is not a migration.
    parent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    icon: Mapped[str | None] = mapped_column(Text)
    color: Mapped[str | None] = mapped_column(Text)
    # Inactive categories are hidden from pickers but stay valid for history and imports.
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    sort_order: Mapped[int | None] = mapped_column(Integer)
    notion_page_id: Mapped[str | None] = mapped_column(Text)  # 32-hex id from the Notion import
