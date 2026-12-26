"""Recurring rules (synced) and the worker's jobs queue (server only)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
TS = postgresql.TIMESTAMP(timezone=True)
JSONB = postgresql.JSONB()


def same_user_fk(column: str, table: str, name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["user_id", column], [f"app.{table}.user_id", f"app.{table}.id"], name=name
    )


def isolate_by_user(table: str) -> None:
    op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
    for operation, clause in (
        ("SELECT", "USING (user_id = app.current_user_id())"),
        ("INSERT", "WITH CHECK (user_id = app.current_user_id())"),
        (
            "UPDATE",
            "USING (user_id = app.current_user_id()) WITH CHECK (user_id = app.current_user_id())",
        ),
    ):
        op.execute(
            f"CREATE POLICY {table}_{operation.lower()} ON app.{table} "
            f"FOR {operation} TO app_rw {clause}"
        )


def upgrade() -> None:
    op.create_table(
        "recurring_transactions",
        sa.Column("id", UUID, nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("server_seq", sa.BigInteger(), nullable=False),
        sa.Column("client_updated_at", TS, nullable=False),
        sa.Column("created_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", TS, nullable=True),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.CHAR(3), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("category_id", UUID, nullable=True),
        sa.Column("payment_method", sa.Text(), nullable=True),
        sa.Column("from_account_id", UUID, nullable=True),
        sa.Column("to_account_id", UUID, nullable=True),
        sa.Column("income_source_id", UUID, nullable=True),
        sa.Column("frequency", sa.Text(), nullable=False),
        sa.Column("day_of_month", sa.SmallInteger(), nullable=True),
        sa.Column("start_on", sa.Date(), nullable=False),
        sa.Column("end_on", sa.Date(), nullable=True),
        sa.Column("next_occurrence_on", sa.Date(), nullable=False),
        sa.Column("approval_mode", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_recurring_transactions"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app.users.id"],
            name="fk_recurring_transactions_user_id_users",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("user_id", "id", name="uq_recurring_transactions_user_id_id"),
        same_user_fk("category_id", "categories", "fk_recurring_category"),
        same_user_fk("from_account_id", "accounts", "fk_recurring_from_account"),
        same_user_fk("to_account_id", "accounts", "fk_recurring_to_account"),
        same_user_fk("income_source_id", "income_sources", "fk_recurring_income_source"),
        sa.CheckConstraint(
            "type IN ('EXPENSE','INCOME','INVESTMENT','TRANSFER')",
            name=op.f("ck_recurring_transactions_type_valid"),
        ),
        sa.CheckConstraint("amount_paise > 0", name=op.f("ck_recurring_transactions_amount_positive")),
        sa.CheckConstraint(
            "length(description) BETWEEN 1 AND 200",
            name=op.f("ck_recurring_transactions_description_length"),
        ),
        sa.CheckConstraint(
            "payment_method IS NULL OR payment_method IN ('UPI','CARD','CASH')",
            name=op.f("ck_recurring_transactions_payment_method_valid"),
        ),
        sa.CheckConstraint(
            "frequency IN ('DAILY','MONTHLY')", name=op.f("ck_recurring_transactions_frequency_valid")
        ),
        sa.CheckConstraint(
            "day_of_month IS NULL OR day_of_month BETWEEN 1 AND 31",
            name=op.f("ck_recurring_transactions_day_range"),
        ),
        sa.CheckConstraint(
            "frequency <> 'MONTHLY' OR day_of_month IS NOT NULL",
            name=op.f("ck_recurring_transactions_monthly_needs_day"),
        ),
        sa.CheckConstraint(
            "end_on IS NULL OR end_on >= start_on",
            name=op.f("ck_recurring_transactions_dates_ordered"),
        ),
        sa.CheckConstraint(
            "approval_mode IN ('AUTO','REQUIRE_APPROVAL')",
            name=op.f("ck_recurring_transactions_approval_mode_valid"),
        ),
        schema="app",
    )
    op.create_index(
        "ix_recurring_transactions_user_id_server_seq",
        "recurring_transactions",
        ["user_id", "server_seq"],
        schema="app",
    )
    op.create_index(
        "ix_recurring_transactions_due",
        "recurring_transactions",
        ["next_occurrence_on"],
        schema="app",
        postgresql_where=sa.text("is_active AND deleted_at IS NULL"),
    )
    isolate_by_user("recurring_transactions")
    # An occurrence points at its rule (the same user, enforced by the composite key).
    op.create_foreign_key(
        "fk_transactions_recurring",
        "transactions",
        "recurring_transactions",
        ["user_id", "recurring_transaction_id"],
        ["user_id", "id"],
        source_schema="app",
        referent_schema="app",
    )

    # Server-only work queue. Rows hold ids only, never amounts or descriptions, so there is no
    # row-level security: the worker must see every user's jobs.
    op.create_table(
        "jobs",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("dedupe_key", sa.Text(), nullable=True),
        sa.Column("payload", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("run_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("5"), nullable=False),
        sa.Column("locked_by", sa.Text(), nullable=True),
        sa.Column("locked_at", TS, nullable=True),
        sa.Column("heartbeat_at", TS, nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", TS, nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_jobs"),
        sa.CheckConstraint(
            "status IN ('queued','running','done','failed')", name=op.f("ck_jobs_status_valid")
        ),
        schema="app",
    )
    # One live job per dedupe key; a finished one doesn't block the next slot.
    op.create_index(
        "ux_jobs_dedupe_live",
        "jobs",
        ["dedupe_key"],
        unique=True,
        schema="app",
        postgresql_where=sa.text("dedupe_key IS NOT NULL AND status IN ('queued','running')"),
    )
    op.create_index(
        "ix_jobs_claimable",
        "jobs",
        ["run_at"],
        schema="app",
        postgresql_where=sa.text("status = 'queued'"),
    )

    # The worker runs as app_rw, which RLS limits to one user at a time. Finding whose rules are
    # due across users needs a narrow SECURITY DEFINER function: it returns user ids only.
    # `at` is the worker's clock (now, or a test hook's date).
    op.execute(
        """
        CREATE FUNCTION app.users_with_due_rules(at timestamptz)
        RETURNS TABLE (user_id uuid)
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = pg_catalog, app
        AS $$
          SELECT DISTINCT r.user_id
            FROM app.recurring_transactions r
            JOIN app.users u ON u.id = r.user_id
           WHERE r.is_active AND r.deleted_at IS NULL AND u.deleted_at IS NULL
             AND r.next_occurrence_on <= (at AT TIME ZONE u.timezone)::date
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app.users_with_due_rules(timestamptz) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION app.users_with_due_rules(timestamptz) TO app_rw")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS app.users_with_due_rules(timestamptz)")
    op.drop_table("jobs", schema="app")
    op.drop_constraint("fk_transactions_recurring", "transactions", schema="app")
    op.drop_table("recurring_transactions", schema="app")
