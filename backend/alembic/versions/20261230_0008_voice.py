"""Voice extraction log: metadata only (never the transcript), also the daily quota counter

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-30

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
TS = postgresql.TIMESTAMP(timezone=True)


def upgrade() -> None:
    op.create_table(
        "voice_extraction_logs",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), server_default=sa.text("'started'"), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("input_chars", sa.Integer(), nullable=False),
        sa.Column("proposals", sa.Integer(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("created_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_voice_extraction_logs"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app.users.id"],
            name="fk_voice_extraction_logs_user_id_users",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "outcome IN ('started','ok','bad_output','unavailable')",
            name=op.f("ck_voice_extraction_logs_outcome_valid"),
        ),
        schema="app",
    )
    op.create_index(
        "ix_voice_extraction_logs_user_id_created_at",
        "voice_extraction_logs",
        ["user_id", "created_at"],
        schema="app",
    )
    op.execute("ALTER TABLE app.voice_extraction_logs ENABLE ROW LEVEL SECURITY")
    for operation, clause in (
        ("SELECT", "USING (user_id = app.current_user_id())"),
        ("INSERT", "WITH CHECK (user_id = app.current_user_id())"),
        (
            "UPDATE",
            "USING (user_id = app.current_user_id()) WITH CHECK (user_id = app.current_user_id())",
        ),
    ):
        op.execute(
            f"CREATE POLICY voice_extraction_logs_{operation.lower()} ON app.voice_extraction_logs "
            f"FOR {operation} TO app_rw {clause}"
        )


def downgrade() -> None:
    op.drop_table("voice_extraction_logs", schema="app")
