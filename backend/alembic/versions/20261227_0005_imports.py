"""Notion import: import_batches, import_rows, and transactions.import_batch_id FK

Name CHECK constraints with op.f("ck_<table>_<name>"): without op.f the naming
convention in app/core/db.py prefixes the name a second time.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-27
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
TS = postgresql.TIMESTAMP(timezone=True)
JSONB = postgresql.JSONB()


def isolate_by_user(table: str) -> None:
    """Row-level security; no DELETE policy (batches are kept as an audit trail)."""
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
        "import_batches",
        sa.Column("id", UUID, nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("source", sa.Text(), server_default=sa.text("'notion_csv'"), nullable=False),
        sa.Column("filename", sa.Text(), nullable=True),
        sa.Column("file_sha256", sa.CHAR(64), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("source_meta", JSONB, nullable=False),
        sa.Column("column_mapping", JSONB, nullable=False),
        sa.Column("options", JSONB, nullable=False),
        sa.Column("validation_stats", JSONB, nullable=True),
        sa.Column("summary", JSONB, nullable=True),
        sa.Column("created_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.Column("validated_at", TS, nullable=True),
        sa.Column("committed_at", TS, nullable=True),
        sa.Column("rolled_back_at", TS, nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_import_batches"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["app.users.id"], name="fk_import_batches_user_id_users", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("user_id", "id", name="uq_import_batches_user_id_id"),
        sa.CheckConstraint(
            "status IN ('UPLOADED','MAPPED','VALIDATED','COMMITTED','ROLLED_BACK','FAILED')",
            name=op.f("ck_import_batches_status_valid"),
        ),
        sa.CheckConstraint("source IN ('notion_csv')", name=op.f("ck_import_batches_source_valid")),
        sa.CheckConstraint(
            "file_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_import_batches_sha256_format")
        ),
        schema="app",
    )
    op.create_index(
        "ux_import_batches_committed_file",
        "import_batches",
        ["user_id", "file_sha256"],
        unique=True,
        schema="app",
        postgresql_where=sa.text("status = 'COMMITTED'"),
    )
    op.create_index(
        "ix_import_batches_user_created", "import_batches", ["user_id", "created_at"], schema="app"
    )

    op.create_table(
        "import_rows",
        sa.Column("batch_id", UUID, nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("raw", JSONB, nullable=False),
        sa.Column("parsed", JSONB, nullable=True),
        sa.Column("fingerprint", sa.CHAR(64), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("included", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("errors", JSONB, nullable=True),
        sa.Column("duplicate_of", sa.Integer(), nullable=True),
        sa.Column("transaction_id", UUID, nullable=True),
        sa.PrimaryKeyConstraint("batch_id", "row_number", name="pk_import_rows"),
        sa.ForeignKeyConstraint(
            ["user_id", "batch_id"],
            ["app.import_batches.user_id", "app.import_batches.id"],
            name="fk_import_rows_batch",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING','VALID','INVALID','LIKELY_DUPLICATE','POSSIBLE_DUPLICATE')",
            name=op.f("ck_import_rows_status_valid"),
        ),
        sa.CheckConstraint(
            "NOT (included AND status IN ('PENDING','INVALID'))",
            name=op.f("ck_import_rows_invalid_not_included"),
        ),
        sa.CheckConstraint("row_number > 0", name=op.f("ck_import_rows_row_number_positive")),
        schema="app",
    )
    op.create_index(
        "ix_import_rows_batch_status", "import_rows", ["batch_id", "status"], schema="app"
    )

    # Imported transactions point at their batch (same user enforced by the composite key).
    op.create_foreign_key(
        "fk_transactions_import_batch",
        "transactions",
        "import_batches",
        ["user_id", "import_batch_id"],
        ["user_id", "id"],
        source_schema="app",
        referent_schema="app",
    )

    isolate_by_user("import_batches")
    isolate_by_user("import_rows")


def downgrade() -> None:
    op.drop_constraint("fk_transactions_import_batch", "transactions", schema="app")
    op.drop_table("import_rows", schema="app")
    op.drop_table("import_batches", schema="app")
