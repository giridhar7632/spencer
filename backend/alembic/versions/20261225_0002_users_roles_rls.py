"""users, user_sync_state, app_rw role and row-level security

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-25
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- runtime role -------------------------------------------------------------------
    # The API connects as app_rw: DML only, no DDL, not the table owner, so RLS applies to it.
    # NOLOGIN here; environments enable login out of band (ALTER ROLE app_rw LOGIN PASSWORD ...)
    # so no credential lives in a migration.
    op.execute(
        """
        DO $$ BEGIN
          IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_rw') THEN
            CREATE ROLE app_rw NOLOGIN;
          END IF;
        END $$
        """
    )
    op.execute("GRANT USAGE ON SCHEMA app TO app_rw")
    # Tables/sequences created by later migrations (same owner) are granted automatically.
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA app "
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_rw"
    )
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA app GRANT USAGE, SELECT ON SEQUENCES TO app_rw")
    # /health/ready reads the revision; the runtime role must never rewrite it.
    op.execute("GRANT SELECT ON app.alembic_version TO app_rw")

    # --- tables -------------------------------------------------------------------------
    op.create_table(
        "users",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("auth_subject", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("display_name", sa.Text(), nullable=True),
        sa.Column("timezone", sa.Text(), server_default=sa.text("'Asia/Kolkata'"), nullable=False),
        sa.Column("base_currency", sa.CHAR(3), server_default=sa.text("'INR'"), nullable=False),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint("length(display_name) BETWEEN 1 AND 80", name=op.f("ck_users_display_name_length")),
        sa.CheckConstraint("base_currency ~ '^[A-Z]{3}$'", name=op.f("ck_users_base_currency_format")),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("auth_subject", name="uq_users_auth_subject"),
        schema="app",
    )
    op.create_table(
        "user_sync_state",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("last_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app.users.id"],
            name="fk_user_sync_state_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name="pk_user_sync_state"),
        schema="app",
    )

    # --- row-level security -------------------------------------------------------------
    # The API sets these two transaction-local settings from a *verified* JWT; clients never can.
    #   app.auth_subject: used only while resolving/provisioning the user from the token.
    #   app.user_id:      used for everything afterwards.
    # Superusers and the table owner bypass RLS, so tests exercise the app_rw role.
    op.execute(
        """
        CREATE FUNCTION app.current_user_id() RETURNS uuid
        LANGUAGE sql STABLE AS $$ SELECT NULLIF(current_setting('app.user_id', true), '')::uuid $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION app.current_auth_subject() RETURNS text
        LANGUAGE sql STABLE AS $$ SELECT NULLIF(current_setting('app.auth_subject', true), '') $$
        """
    )
    op.execute("ALTER TABLE app.users ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.user_sync_state ENABLE ROW LEVEL SECURITY")

    op.execute(
        """
        CREATE POLICY users_select ON app.users FOR SELECT TO app_rw
        USING (id = app.current_user_id() OR auth_subject = app.current_auth_subject())
        """
    )
    op.execute(
        """
        CREATE POLICY users_insert ON app.users FOR INSERT TO app_rw
        WITH CHECK (auth_subject = app.current_auth_subject())
        """
    )
    op.execute(
        """
        CREATE POLICY users_update ON app.users FOR UPDATE TO app_rw
        USING (id = app.current_user_id()) WITH CHECK (id = app.current_user_id())
        """
    )
    # No DELETE policy on users: deletion is an explicit admin job (Task 16).
    for operation, clause in (
        ("SELECT", "USING (user_id = app.current_user_id())"),
        ("INSERT", "WITH CHECK (user_id = app.current_user_id())"),
        ("UPDATE", "USING (user_id = app.current_user_id()) "
                   "WITH CHECK (user_id = app.current_user_id())"),
    ):
        op.execute(
            f"CREATE POLICY sync_state_{operation.lower()} ON app.user_sync_state "
            f"FOR {operation} TO app_rw {clause}"
        )


def downgrade() -> None:
    op.drop_table("user_sync_state", schema="app")
    op.drop_table("users", schema="app")  # policies are dropped with their tables
    op.execute("DROP FUNCTION app.current_auth_subject()")
    op.execute("DROP FUNCTION app.current_user_id()")
    op.execute("REVOKE SELECT ON app.alembic_version FROM app_rw")
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA app REVOKE USAGE, SELECT ON SEQUENCES FROM app_rw")
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA app "
        "REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM app_rw"
    )
    op.execute("REVOKE USAGE ON SCHEMA app FROM app_rw")
    # The role is cluster-wide and may be used by other databases/schemas, so it is kept.
