"""Application settings. 12-factor: everything comes from the environment."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["local", "test", "staging", "prod"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # SQLAlchemy URL. Must use the asyncpg driver.
    database_url: str = "postgresql+asyncpg://spencer:spencer@localhost:5432/spencer"
    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=5, ge=0)
    # Supabase's transaction-mode pooler does not support prepared statements.
    # 0 disables asyncpg's statement cache so it works behind that pooler too.
    db_statement_cache_size: int = Field(default=0, ge=0)

    # Supabase project URL, e.g. https://abcd.supabase.co (no trailing slash needed).
    # Issuer and JWKS URL derive from it; override only for self-hosted setups.
    supabase_url: str = "http://localhost:54321"
    jwt_audience: str = "authenticated"
    jwt_issuer: str | None = None
    jwks_url: str | None = None
    jwks_cache_ttl_seconds: int = Field(default=600, ge=1)
    # Floor between JWKS refetches, so garbage `kid`s cannot make us hammer Supabase.
    jwks_min_refetch_seconds: int = Field(default=30, ge=0)
    jwks_fetch_timeout_seconds: float = Field(default=5.0, gt=0)

    @property
    def effective_jwt_issuer(self) -> str:
        return self.jwt_issuer or f"{self.supabase_url.rstrip('/')}/auth/v1"

    @property
    def effective_jwks_url(self) -> str:
        return self.jwks_url or f"{self.effective_jwt_issuer}/.well-known/jwks.json"

    # Strings longer than this are truncated by the logging redactor.
    log_max_string_length: int = Field(default=256, ge=16)

    # Voice entry (plan section 13). Without a key, POST /voice/extract answers 503.
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-4o-mini"
    openai_timeout_seconds: float = Field(default=15.0, gt=0)
    voice_daily_quota: int = Field(default=50, ge=0)

    # Account deletion also removes the Supabase sign-in through its admin API. Server-only:
    # never ship this key in the app. Without it the worker deletes the data and logs a warning.
    supabase_service_role_key: SecretStr | None = None

    # Per-user rate limit (token bucket, in process: right for one instance; see the ADR).
    rate_limit_per_minute: int = Field(default=120, ge=1)
    rate_limit_burst: int = Field(default=60, ge=1)

    # Largest request body accepted, except file uploads (imports have their own limit).
    max_request_bytes: int = Field(default=1_048_576, ge=1024)


@lru_cache
def get_settings() -> Settings:
    return Settings()
