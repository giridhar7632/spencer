import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.voice.models import VoiceExtractionLog


class VoiceLogRepository:
    """The log is server-only metadata, not synced, so it skips BaseRepository/ChangeRecorder."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def lock_user(self, user_id: uuid.UUID) -> None:
        """Serialises quota checks per user until the transaction ends."""
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('voice:' || :user_id))"),
            {"user_id": str(user_id)},
        )

    async def count_since(self, user_id: uuid.UUID, start: datetime) -> int:
        v = VoiceExtractionLog
        stmt = select(func.count()).where(
            v.user_id == user_id, v.created_at >= start, v.outcome != "unavailable"
        )
        return int((await self.session.execute(stmt)).scalar_one())

    async def start(self, user_id: uuid.UUID, model: str, input_chars: int) -> int:
        row = VoiceExtractionLog(user_id=user_id, model=model, input_chars=input_chars)
        self.session.add(row)
        await self.session.flush()
        return row.id

    async def finish(self, user_id: uuid.UUID, log_id: int, **values: Any) -> None:
        v = VoiceExtractionLog
        await self.session.execute(
            update(v).where(v.user_id == user_id, v.id == log_id).values(**values)
        )
