"""Add vendor_profiles and vendor_aliases tables with forced tenant RLS."""

from pathlib import Path

from alembic import op

revision = "0004"
down_revision = "0003"

SQL = Path(__file__).resolve().parents[1] / "sql"


def upgrade() -> None:
    raw = op.get_bind().connection.driver_connection
    raw.execute((SQL / "0004_vendor_memory.sql").read_text())


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS vendor_aliases;
        DROP TABLE IF EXISTS vendor_profiles;
        """
    )
