"""FastAPI application factory.

Run with: uvicorn app.main:create_app --factory
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import APIRouter, FastAPI

from app.core.config import Settings, get_settings
from app.core.db import build_engine, build_sessionmaker
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import BodySizeLimitMiddleware, RequestContextMiddleware
from app.core.ratelimit import RateLimiter
from app.core.security import TokenVerifier
from app.modules.accounts.router import router as accounts_router
from app.modules.accounts.router import settings_router
from app.modules.analytics.router import router as analytics_router
from app.modules.categories.router import router as categories_router
from app.modules.health.router import router as health_router
from app.modules.imports.csv_io import MAX_FILE_BYTES as IMPORT_MAX_FILE_BYTES
from app.modules.imports.router import router as imports_router
from app.modules.income.router import router as income_router
from app.modules.privacy.router import router as privacy_router
from app.modules.recurring.router import router as recurring_router
from app.modules.reports.router import router as reports_router
from app.modules.sync.router import router as sync_router
from app.modules.transactions.router import balances_router
from app.modules.transactions.router import router as transactions_router
from app.modules.trips.router import router as trips_router
from app.modules.users.router import router as users_router
from app.modules.voice.extractor import OpenAIExtractor, UnconfiguredExtractor, VoiceExtractor
from app.modules.voice.router import router as voice_router

API_PREFIX = "/api/v1"


def default_extractor(settings: Settings) -> VoiceExtractor:
    if settings.openai_api_key is None:
        return UnconfiguredExtractor()
    return OpenAIExtractor(
        api_key=settings.openai_api_key.get_secret_value(),
        model=settings.openai_model,
        timeout=settings.openai_timeout_seconds,
    )


def create_app(
    settings: Settings | None = None,
    token_verifier: TokenVerifier | None = None,
    voice_extractor: VoiceExtractor | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_max_string_length)
    log = structlog.get_logger(__name__)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = build_engine(
            settings,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
        )
        app.state.engine = engine
        app.state.sessionmaker = build_sessionmaker(engine)
        log.info("startup", environment=settings.environment)
        try:
            yield
        finally:
            await engine.dispose()
            log.info("shutdown")

    app = FastAPI(
        title="Spencer API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None if settings.environment == "prod" else "/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    # Injectable so tests can verify tokens against a local key pair instead of Supabase.
    app.state.token_verifier = token_verifier or TokenVerifier(settings)
    # Injectable so tests use a scripted model instead of OpenAI.
    app.state.voice_extractor = voice_extractor or default_extractor(settings)
    app.state.rate_limiter = RateLimiter(settings.rate_limit_per_minute, settings.rate_limit_burst)
    # Added first, so it runs inside RequestContextMiddleware and its 413s carry a request id.
    app.add_middleware(
        BodySizeLimitMiddleware,
        default=settings.max_request_bytes,
        limits={f"{API_PREFIX}/imports": IMPORT_MAX_FILE_BYTES + 64 * 1024},  # file + form overhead
    )
    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)

    api = APIRouter(prefix=API_PREFIX)
    api.include_router(health_router)
    api.include_router(users_router)
    api.include_router(privacy_router)
    api.include_router(balances_router)  # before accounts: /accounts/balances vs /{id}
    api.include_router(accounts_router)
    api.include_router(settings_router)
    api.include_router(categories_router)
    api.include_router(trips_router)
    api.include_router(recurring_router)
    api.include_router(sync_router)
    api.include_router(income_router)
    api.include_router(transactions_router)
    api.include_router(analytics_router)
    api.include_router(reports_router)
    api.include_router(imports_router)
    api.include_router(voice_router)
    app.include_router(api)
    return app
