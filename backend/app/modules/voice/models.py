import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Identity, Index, Integer, Text, text
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class VoiceExtractionLog(Base):
    """One extraction attempt: metadata only, never the transcript. Doubles as the quota counter."""

    __tablename__ = "voice_extraction_logs"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ('started','ok','bad_output','unavailable')", name="outcome_valid"
        ),
        Index("ix_voice_extraction_logs_user_id_created_at", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.users.id", ondelete="CASCADE")
    )
    model: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(Text, server_default=text("'started'"))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    input_chars: Mapped[int] = mapped_column(Integer)
    proposals: Mapped[int | None] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=text("now()")
    )
