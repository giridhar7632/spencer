import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


class ChangeRecorder:
    """Hands out per-user, strictly increasing sequence numbers for the sync protocol.

    The UPDATE takes a row lock on the user's `user_sync_state` row that is held until the
    surrounding transaction ends. That serialises one user's writes, so sequence order equals
    commit order and a client pulling `server_seq > cursor` can never skip a change that
    commits late (plan section 8). A global Postgres sequence cannot give that guarantee.

    The allocation lives in the caller's transaction: if the write rolls back, so does the number.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def next_seq(self, user_id: uuid.UUID, count: int = 1) -> int:
        """Reserve `count` numbers and return the LAST one (the range is last-count+1 .. last)."""
        result = await self._session.execute(
            text(
                "UPDATE app.user_sync_state SET last_seq = last_seq + :n "
                "WHERE user_id = :user_id RETURNING last_seq"
            ),
            {"n": count, "user_id": user_id},
        )
        last = result.scalar_one_or_none()
        if last is None:
            raise RuntimeError("user_sync_state row missing (user not provisioned?)")
        return int(last)
