"""reference data: accounts, payment_method_defaults, categories, trips, income_sources

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-26
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
TS = postgresql.TIMESTAMP(timezone=True)


def sync_columns() -> list[sa.Column]:  # type: ignore[type-arg]
    return [
        sa.Column("id", UUID, nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("server_seq", sa.BigInteger(), nullable=False),
        sa.Column("client_updated_at", TS, nullable=False),
        sa.Column("created_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", TS, nullable=True),
    ]


def sync_constraints(table: str) -> list[sa.schema.SchemaItem]:
    return [
        sa.PrimaryKeyConstraint("id", name=f"pk_{table}"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["app.users.id"], name=f"fk_{table}_user_id_users", ondelete="CASCADE"
        ),
    ]


def unique_name_index(table: str) -> None:
    op.create_index(
        f"ux_{table}_name",
        table,
        ["user_id", sa.text("lower(name)")],
        unique=True,
        schema="app",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def seq_index(table: str) -> None:
    op.create_index(f"ix_{table}_user_id_server_seq", table, ["user_id", "server_seq"], schema="app")


def isolate_by_user(table: str) -> None:
    """RLS: the runtime role sees and writes only its own rows. No DELETE policy on purpose:
    deletes are tombstones (UPDATE); hard deletes are an explicit admin job."""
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
        "accounts",
        *sync_columns(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("institution", sa.Text(), nullable=True),
        sa.Column(
            "opening_balance_paise", sa.BigInteger(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("opening_balance_on", sa.Date(), nullable=True),
        sa.Column("is_archived", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default=sa.text("0"), nullable=False),
        *sync_constraints("accounts"),
        sa.CheckConstraint("length(name) BETWEEN 1 AND 60", name=op.f("ck_accounts_name_length")),
        sa.CheckConstraint(
            "type IN ('BANK','CREDIT_CARD','CASH','INVESTMENT','OTHER')", name=op.f("ck_accounts_type_valid")
        ),
        sa.CheckConstraint(
            "abs(opening_balance_paise) <= 10000000000000", name=op.f("ck_accounts_opening_balance_range")
        ),
        sa.UniqueConstraint("user_id", "id", name="uq_accounts_user_id_id"),
        schema="app",
    )
    unique_name_index("accounts")
    seq_index("accounts")

    op.create_table(
        "payment_method_defaults",
        *sync_columns(),
        sa.Column("payment_method", sa.Text(), nullable=False),
        sa.Column("account_id", UUID, nullable=False),
        *sync_constraints("payment_method_defaults"),
        sa.CheckConstraint(
            "payment_method IN ('UPI','CARD','CASH')",
            name=op.f("ck_payment_method_defaults_payment_method_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id", "account_id"],
            ["app.accounts.user_id", "app.accounts.id"],
            name="fk_payment_method_defaults_user_id_accounts",
        ),
        sa.UniqueConstraint(
            "user_id", "payment_method", name="uq_payment_method_defaults_user_method"
        ),
        schema="app",
    )
    seq_index("payment_method_defaults")

    op.create_table(
        "categories",
        *sync_columns(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("parent_id", UUID, nullable=True),
        sa.Column("icon", sa.Text(), nullable=True),
        sa.Column("color", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=True),
        sa.Column("notion_page_id", sa.Text(), nullable=True),
        *sync_constraints("categories"),
        sa.CheckConstraint("length(name) BETWEEN 1 AND 60", name=op.f("ck_categories_name_length")),
        sa.CheckConstraint("kind IN ('EXPENSE','INVESTMENT')", name=op.f("ck_categories_kind_valid")),
        sa.CheckConstraint(
            "icon IS NULL OR length(icon) BETWEEN 1 AND 40", name=op.f("ck_categories_icon_length")
        ),
        sa.CheckConstraint(
            "color IS NULL OR color ~ '^#[0-9A-Fa-f]{6}$'", name=op.f("ck_categories_color_format")
        ),
        sa.ForeignKeyConstraint(
            ["user_id", "parent_id"],
            ["app.categories.user_id", "app.categories.id"],
            name="fk_categories_user_id_categories",
        ),
        sa.UniqueConstraint("user_id", "id", name="uq_categories_user_id_id"),
        schema="app",
    )
    unique_name_index("categories")
    seq_index("categories")

    op.create_table(
        "trips",
        *sync_columns(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("start_on", sa.Date(), nullable=True),
        sa.Column("end_on", sa.Date(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        *sync_constraints("trips"),
        sa.CheckConstraint("length(name) BETWEEN 1 AND 80", name=op.f("ck_trips_name_length")),
        sa.CheckConstraint("notes IS NULL OR length(notes) <= 2000", name=op.f("ck_trips_notes_length")),
        sa.CheckConstraint(
            "end_on IS NULL OR start_on IS NULL OR end_on >= start_on", name=op.f("ck_trips_dates_ordered")
        ),
        sa.UniqueConstraint("user_id", "id", name="uq_trips_user_id_id"),
        schema="app",
    )
    unique_name_index("trips")
    seq_index("trips")

    op.create_table(
        "income_sources",
        *sync_columns(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("default_account_id", UUID, nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        *sync_constraints("income_sources"),
        sa.CheckConstraint("length(name) BETWEEN 1 AND 60", name=op.f("ck_income_sources_name_length")),
        sa.ForeignKeyConstraint(
            ["user_id", "default_account_id"],
            ["app.accounts.user_id", "app.accounts.id"],
            name="fk_income_sources_user_id_accounts",
        ),
        sa.UniqueConstraint("user_id", "id", name="uq_income_sources_user_id_id"),
        schema="app",
    )
    unique_name_index("income_sources")
    seq_index("income_sources")

    # app_rw gets DML on these automatically (default privileges set in 0002).
    for table in ("accounts", "payment_method_defaults", "categories", "trips", "income_sources"):
        isolate_by_user(table)


def downgrade() -> None:
    # Children first: they hold composite foreign keys into accounts / categories.
    for table in ("income_sources", "trips", "categories", "payment_method_defaults", "accounts"):
        op.drop_table(table, schema="app")
