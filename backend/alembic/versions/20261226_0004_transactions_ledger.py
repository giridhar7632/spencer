"""transactions ledger and the ledger_entries view

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-26
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
TS = postgresql.TIMESTAMP(timezone=True)

# Mirrors app/modules/transactions/domain.py:validate_shape. The service checks first and
# returns friendly errors; these constraints guarantee the ledger even if a bug bypasses it.
SHAPE_CHECKS = {
    "type_valid": "type IN ('EXPENSE','INCOME','TRANSFER','INVESTMENT','REFUND')",
    "status_valid": "status IN ('POSTED','PENDING_APPROVAL','SKIPPED')",
    "source_valid": "source IN ('MANUAL','VOICE','RECURRING','NOTION_IMPORT')",
    "payment_method_valid": "payment_method IS NULL OR payment_method IN ('UPI','CARD','CASH')",
    "amount_range": "amount_paise > 0 AND amount_paise <= 100000000000",
    "currency_format": "currency ~ '^[A-Z]{3}$'",
    "description_length": "length(description) BETWEEN 1 AND 200",
    "notes_length": "notes IS NULL OR length(notes) <= 2000",
    "expense_shape": (
        "type <> 'EXPENSE' OR (to_account_id IS NULL AND (source = 'NOTION_IMPORT' "
        "OR (from_account_id IS NOT NULL AND category_id IS NOT NULL)))"
    ),
    "income_shape": (
        "type <> 'INCOME' OR (from_account_id IS NULL AND to_account_id IS NOT NULL "
        "AND category_id IS NULL)"
    ),
    "transfer_shape": (
        "type <> 'TRANSFER' OR (from_account_id IS NOT NULL AND to_account_id IS NOT NULL "
        "AND from_account_id <> to_account_id AND category_id IS NULL)"
    ),
    "investment_shape": (
        "type <> 'INVESTMENT' OR (to_account_id IS NOT NULL "
        "AND (from_account_id IS NOT NULL OR source = 'NOTION_IMPORT') "
        "AND (from_account_id IS NULL OR from_account_id <> to_account_id))"
    ),
    "refund_shape": (
        "type <> 'REFUND' OR (from_account_id IS NULL AND to_account_id IS NOT NULL "
        "AND category_id IS NOT NULL)"
    ),
    "income_source_only_income": "income_source_id IS NULL OR type = 'INCOME'",
    "refund_of_only_refund": (
        "refund_of_transaction_id IS NULL OR (type = 'REFUND' AND refund_of_transaction_id <> id)"
    ),
    "recurrence_pair": "(recurring_transaction_id IS NULL) = (recurrence_occurrence_on IS NULL)",
    "import_pair": "(import_batch_id IS NULL) = (import_row_number IS NULL)",
}


def same_user_fk(column: str, table: str, name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["user_id", column], [f"app.{table}.user_id", f"app.{table}.id"], name=name
    )


def upgrade() -> None:
    op.create_table(
        "transactions",
        sa.Column("id", UUID, nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("server_seq", sa.BigInteger(), nullable=False),
        sa.Column("client_updated_at", TS, nullable=False),
        sa.Column("created_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", TS, nullable=True),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'POSTED'"), nullable=False),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.CHAR(3), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("occurred_on", sa.Date(), nullable=False),
        sa.Column("occurred_at", TS, nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("category_id", UUID, nullable=True),
        sa.Column("payment_method", sa.Text(), nullable=True),
        sa.Column("from_account_id", UUID, nullable=True),
        sa.Column("to_account_id", UUID, nullable=True),
        sa.Column("income_source_id", UUID, nullable=True),
        sa.Column("trip_id", UUID, nullable=True),
        sa.Column("refund_of_transaction_id", UUID, nullable=True),
        sa.Column("recurring_transaction_id", UUID, nullable=True),
        sa.Column("recurrence_occurrence_on", sa.Date(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("import_batch_id", UUID, nullable=True),
        sa.Column("import_row_number", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_transactions"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["app.users.id"], name="fk_transactions_user_id_users", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("user_id", "id", name="uq_transactions_user_id_id"),
        same_user_fk("category_id", "categories", "fk_transactions_category"),
        same_user_fk("from_account_id", "accounts", "fk_transactions_from_account"),
        same_user_fk("to_account_id", "accounts", "fk_transactions_to_account"),
        same_user_fk("trip_id", "trips", "fk_transactions_trip"),
        same_user_fk("income_source_id", "income_sources", "fk_transactions_income_source"),
        same_user_fk("refund_of_transaction_id", "transactions", "fk_transactions_refund_of"),
        *(
            sa.CheckConstraint(sql, name=op.f(f"ck_transactions_{name}"))
            for name, sql in SHAPE_CHECKS.items()
        ),
        schema="app",
    )
    where_live = sa.text("deleted_at IS NULL")
    op.create_index(
        "ix_transactions_user_date",
        "transactions",
        ["user_id", "occurred_on", "id"],
        schema="app",
        postgresql_where=where_live,
    )
    op.create_index(
        "ix_transactions_user_category_date",
        "transactions",
        ["user_id", "category_id", "occurred_on"],
        schema="app",
        postgresql_where=where_live,
    )
    op.create_index(
        "ix_transactions_user_id_server_seq", "transactions", ["user_id", "server_seq"], schema="app"
    )
    op.create_index(
        "ix_transactions_refund_of",
        "transactions",
        ["refund_of_transaction_id"],
        schema="app",
        postgresql_where=sa.text("refund_of_transaction_id IS NOT NULL"),
    )
    op.create_index(
        "ux_transactions_occurrence",
        "transactions",
        ["recurring_transaction_id", "recurrence_occurrence_on"],
        unique=True,
        schema="app",
        postgresql_where=sa.text("recurring_transaction_id IS NOT NULL"),
    )
    op.create_index(
        "ix_transactions_import_batch",
        "transactions",
        ["import_batch_id"],
        schema="app",
        postgresql_where=sa.text("import_batch_id IS NOT NULL"),
    )

    op.execute("ALTER TABLE app.transactions ENABLE ROW LEVEL SECURITY")
    for operation, clause in (
        ("SELECT", "USING (user_id = app.current_user_id())"),
        ("INSERT", "WITH CHECK (user_id = app.current_user_id())"),
        (
            "UPDATE",
            "USING (user_id = app.current_user_id()) WITH CHECK (user_id = app.current_user_id())",
        ),
    ):
        op.execute(
            f"CREATE POLICY transactions_{operation.lower()} ON app.transactions "
            f"FOR {operation} TO app_rw {clause}"
        )

    # Double-entry view, derived and never stored. security_invoker makes the caller's row-level
    # security apply through the view; without it a view runs as its owner and would bypass RLS.
    op.execute(
        """
        CREATE VIEW app.ledger_entries WITH (security_invoker = true) AS
          SELECT user_id, id AS transaction_id, from_account_id AS account_id,
                 -amount_paise AS delta_paise, occurred_on
            FROM app.transactions
           WHERE from_account_id IS NOT NULL AND status = 'POSTED' AND deleted_at IS NULL
          UNION ALL
          SELECT user_id, id, to_account_id, amount_paise, occurred_on
            FROM app.transactions
           WHERE to_account_id IS NOT NULL AND status = 'POSTED' AND deleted_at IS NULL
        """
    )
    op.execute("GRANT SELECT ON app.ledger_entries TO app_rw")


def downgrade() -> None:
    op.execute("DROP VIEW app.ledger_entries")
    op.drop_table("transactions", schema="app")
