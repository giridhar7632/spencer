"""Sync protocol: processed_operations (idempotency) and sync_conflicts (LWW audit log)

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
TS = postgresql.TIMESTAMP(timezone=True)
JSONB = postgresql.JSONB()


def isolate_by_user(table: str) -> None:
    """Row-level security for the API role: a user sees and writes only their own rows."""
    op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
    for operation, clause in (
        ("SELECT", "USING (user_id = app.current_user_id())"),
        ("INSERT", "WITH CHECK (user_id = app.current_user_id())"),
    ):
        op.execute(
            f"CREATE POLICY {table}_{operation.lower()} ON app.{table} "
            f"FOR {operation} TO app_rw {clause}"
        )


def upgrade() -> None:
    op.create_table(
        "processed_operations",
        sa.Column("op_id", UUID, nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("entity_id", UUID, nullable=False),
        sa.Column("result", JSONB, nullable=False),
        sa.Column("created_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("op_id", name="pk_processed_operations"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app.users.id"],
            name="fk_processed_operations_user_id_users",
            ondelete="CASCADE",
        ),
        schema="app",
    )
    op.create_index(
        "ix_processed_operations_created", "processed_operations", ["created_at"], schema="app"
    )
    op.create_table(
        "sync_conflicts",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("entity_id", UUID, nullable=False),
        sa.Column("op_id", UUID, nullable=False),
        sa.Column("winner", sa.Text(), nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=False),
        sa.Column("server_version", sa.Integer(), nullable=False),
        sa.Column("losing_payload", JSONB, nullable=False),
        sa.Column("created_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_sync_conflicts"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["app.users.id"], name="fk_sync_conflicts_user_id_users", ondelete="CASCADE"
        ),
        sa.CheckConstraint(
            "winner IN ('server','client')", name=op.f("ck_sync_conflicts_winner_valid")
        ),
        schema="app",
    )
    op.create_index(
        "ix_sync_conflicts_user_entity",
        "sync_conflicts",
        ["user_id", "entity", "entity_id"],
        schema="app",
    )
    isolate_by_user("processed_operations")
    isolate_by_user("sync_conflicts")
    # The worker purges old operations for every user. It runs as app_rw, which RLS limits to
    # one user, so the purge is a narrow SECURITY DEFINER function owned by the migration role.
    op.execute(
        """
        CREATE FUNCTION app.purge_processed_operations(older_than interval)
        RETURNS bigint
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = pg_catalog, app
        AS $$
          WITH gone AS (
            DELETE FROM app.processed_operations WHERE created_at < now() - older_than
            RETURNING 1
          )
          SELECT count(*) FROM gone
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app.purge_processed_operations(interval) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION app.purge_processed_operations(interval) TO app_rw")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS app.purge_processed_operations(interval)")
    op.drop_table("sync_conflicts", schema="app")
    op.drop_table("processed_operations", schema="app")
