"""Account deletion: app.purge_user(user_id) for the deletion job

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-31

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The worker runs as app_rw, which has no DELETE policy on app.users. This narrow
    # SECURITY DEFINER function deletes one user row, and only one already marked deleted by
    # DELETE /me; every user-owned table cascades from app.users. Returns 1, or 0 when there
    # was nothing to purge (so a retried job is harmless).
    op.execute(
        """
        CREATE FUNCTION app.purge_user(target uuid)
        RETURNS integer
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = pg_catalog, app
        AS $$
          WITH gone AS (
            DELETE FROM app.users WHERE id = target AND deleted_at IS NOT NULL RETURNING 1
          )
          SELECT count(*)::integer FROM gone
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app.purge_user(uuid) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION app.purge_user(uuid) TO app_rw")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS app.purge_user(uuid)")
