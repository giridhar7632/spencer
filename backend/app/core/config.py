"""Application settings. 12-factor: everything comes from the environment."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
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

    # Strings longer than this are truncated by the logging redactor.
    log_max_string_length: int = Field(default=256, ge=16)


@lru_cache
def get_settings() -> Settings:
    return Settings()
