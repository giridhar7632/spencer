"""Async SQLAlchemy engine, session factory and declarative base."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Request
from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import Settings

DB_SCHEMA = "app"

# Deterministic constraint names keep Alembic autogenerate and downgrades predictable.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(schema=DB_SCHEMA, naming_convention=NAMING_CONVENTION)


def build_engine(settings: Settings, **kwargs: object) -> AsyncEngine:
    return create_async_engine(
        settings.database_url,
        connect_args={"statement_cache_size": settings.db_statement_cache_size},
        pool_pre_ping=True,
        **kwargs,
    )


def build_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def set_rls_context(
    session: AsyncSession,
    *,
    user_id: uuid.UUID | None = None,
    auth_subject: str | None = None,
) -> None:
    """Tell Postgres whose rows this transaction may see (row-level security).

    Values are transaction-local (`set_config(..., true)`), so they cannot leak to the next
    request that reuses the pooled connection. Must be called inside an open transaction.
    """
    if user_id is not None:
        await session.execute(
            text("SELECT set_config('app.user_id', :value, true)"), {"value": str(user_id)}
        )
    if auth_subject is not None:
        await session.execute(
            text("SELECT set_config('app.auth_subject', :value, true)"), {"value": auth_subject}
        )


@asynccontextmanager
async def user_transaction(
    session: AsyncSession, user_id: uuid.UUID
) -> AsyncIterator[AsyncSession]:
    """Open a transaction scoped to one user. Every service write/read for user data uses this."""
    async with session.begin():
        await set_rls_context(session, user_id=user_id)
        yield session


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One AsyncSession per request. Services open transactions explicitly."""
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as session:
        yield session
