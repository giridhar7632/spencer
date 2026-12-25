"""create app schema

Revision ID: 0001
Revises:
Create Date: 2026-12-25
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # env.py also creates the schema so Alembic can place its version table in it.
    # Repeating it here keeps the migration self-describing and idempotent.
    op.execute("CREATE SCHEMA IF NOT EXISTS app")


def downgrade() -> None:
    # The version table lives in `app`, so the schema itself is left in place.
    pass
