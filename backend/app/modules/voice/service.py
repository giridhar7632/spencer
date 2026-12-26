"""POST /voice/extract: quota, the model call, post-validation and the metadata-only log.

The model call happens outside any database transaction. A first short transaction reserves a
quota slot (a log row with outcome `started`, under a per-user advisory lock, so two requests at
once can't both take the last slot); a second one reads the context for post-validation and
records the outcome. Transport failures (`unavailable`) don't use up the quota.
"""

import time
from datetime import timedelta
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.db import user_transaction
from app.core.errors import AppError, UnprocessableError
from app.modules.accounts.service import AccountService
from app.modules.categories.service import CategoryService
from app.modules.transactions.service import TransactionService
from app.modules.users.service import CurrentUser
from app.modules.voice.enrich import DATE_WINDOW_DAYS, CategoryRef, Context, RecentTxn, enrich
from app.modules.voice.extractor import (
    ExtractionRequest,
    ExtractionResult,
    VoiceBadOutputError,
    VoiceExtractor,
)
from app.modules.voice.repository import VoiceLogRepository
from app.modules.voice.schemas import VoiceExtractIn, VoiceExtractOut

log = structlog.get_logger(__name__)


class VoiceQuotaExceededError(AppError):
    status_code = 429
    code = "VOICE_QUOTA_EXCEEDED"
    title = "Daily voice limit reached"
    retryable = True


# `today` is the day the note was spoken. A draft recorded offline may be read days later.
TODAY_MAX_AGE_DAYS = 7


class InvalidTodayError(UnprocessableError):
    code = "INVALID_TODAY"
    title = "`today` must be within the last 7 days in that timezone"


class VoiceService:
    def __init__(self, session: AsyncSession, extractor: VoiceExtractor, daily_quota: int) -> None:
        self._session = session
        self._extractor = extractor
        self._quota = daily_quota
        self._logs = VoiceLogRepository(session)
        self._categories = CategoryService(session)
        self._accounts = AccountService(session)
        self._ledger = TransactionService(session)

    async def extract(self, user: CurrentUser, body: VoiceExtractIn) -> VoiceExtractOut:
        now = utcnow()
        age = (now.astimezone(ZoneInfo(body.timezone)).date() - body.today).days
        if not -1 <= age <= TODAY_MAX_AGE_DAYS:  # -1: the phone's clock can be a little ahead
            raise InvalidTodayError()

        # The quota day follows the profile's timezone, which the client can't switch per call.
        zone = ZoneInfo(user.timezone)
        local_now = now.astimezone(zone)
        day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
        async with user_transaction(self._session, user.id):
            await self._logs.lock_user(user.id)
            used = await self._logs.count_since(user.id, day_start)
            if used >= self._quota:
                tomorrow = day_start + timedelta(days=1)
                raise VoiceQuotaExceededError(
                    limit=self._quota,
                    retry_after_seconds=max(1, int((tomorrow - local_now).total_seconds())),
                )
            categories = [
                CategoryRef(c.id, c.name)
                for c in await self._categories.list_in_transaction(user.id)
                if c.is_active and c.kind == "EXPENSE"
            ]
            log_id = await self._logs.start(user.id, self._extractor.model, len(body.transcript))

        started = time.monotonic()
        request = ExtractionRequest(body.transcript, body.today, [c.name for c in categories])
        try:
            result = await self._extractor.extract(request)
        except AppError as exc:
            outcome = "bad_output" if isinstance(exc, VoiceBadOutputError) else "unavailable"
            await self._finish(user, log_id, outcome, started)
            raise

        async with user_transaction(self._session, user.id):
            recent = await self._ledger.since_in_transaction(
                user.id,
                body.today - timedelta(days=DATE_WINDOW_DAYS),
                ("EXPENSE", "INCOME", "REFUND"),
            )
            ctx = Context(
                today=body.today,
                categories=categories,
                defaults=await self._accounts.defaults_in_transaction(user.id),
                last_method=await self._ledger.last_payment_method_in_transaction(user.id),
                recent=[
                    RecentTxn(
                        t.id, t.type, t.amount_paise, t.description, t.occurred_on, t.category_id
                    )
                    for t in recent
                ],
            )
            proposals, unparsed = enrich(result.extraction, ctx)
            await self._record(user, log_id, "ok", started, result, len(proposals))
        return VoiceExtractOut(
            proposals=proposals,
            unparsed_fragments=unparsed,
            quota_remaining=max(0, self._quota - used - 1),
        )

    async def _finish(self, user: CurrentUser, log_id: int, outcome: str, started: float) -> None:
        async with user_transaction(self._session, user.id):
            await self._record(user, log_id, outcome, started, None, None)

    async def _record(
        self,
        user: CurrentUser,
        log_id: int,
        outcome: str,
        started: float,
        result: ExtractionResult | None,
        proposals: int | None,
    ) -> None:
        latency_ms = int((time.monotonic() - started) * 1000)
        await self._logs.finish(
            user.id,
            log_id,
            outcome=outcome,
            latency_ms=latency_ms,
            proposals=proposals,
            input_tokens=result.input_tokens if result else None,
            output_tokens=result.output_tokens if result else None,
        )
        log.info(
            "voice_extraction",
            outcome=outcome,
            model=self._extractor.model,
            latency_ms=latency_ms,
            proposal_count=proposals,
            input_tokens=result.input_tokens if result else None,
            output_tokens=result.output_tokens if result else None,
        )
