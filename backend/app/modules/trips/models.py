from datetime import date

from sqlalchemy import CheckConstraint, Date, Index, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.shared.sync_columns import SyncColumns


class Trip(SyncColumns, Base):
    __tablename__ = "trips"
    __table_args__ = (
        CheckConstraint("length(name) BETWEEN 1 AND 80", name="name_length"),
        CheckConstraint("notes IS NULL OR length(notes) <= 2000", name="notes_length"),
        CheckConstraint(
            "end_on IS NULL OR start_on IS NULL OR end_on >= start_on", name="dates_ordered"
        ),
        UniqueConstraint("user_id", "id", name="uq_trips_user_id_id"),
        Index(
            "ux_trips_name",
            "user_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_trips_user_id_server_seq", "user_id", "server_seq"),
    )

    name: Mapped[str] = mapped_column(Text)
    start_on: Mapped[date | None] = mapped_column(Date)
    end_on: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
