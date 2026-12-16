"""Add multi-tenant users table with forced RLS, login lookup, and tenant config update grant."""

from pathlib import Path

from alembic import op

revision = "0003"
down_revision = "0002"

SQL = Path(__file__).resolve().parents[1] / "sql"


def upgrade() -> None:
    raw = op.get_bind().connection.driver_connection
    raw.execute((SQL / "0003_users.sql").read_text())


def downgrade() -> None:
    op.execute(
        """
        REVOKE EXECUTE ON FUNCTION auth_lookup_user(text) FROM docint_api;
        DROP FUNCTION IF EXISTS auth_lookup_user(text);
        REVOKE UPDATE (config) ON tenants FROM docint_api;
        DROP TABLE IF EXISTS users;
        """
    )
