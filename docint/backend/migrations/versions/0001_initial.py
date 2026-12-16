"""Initial tables, roles and row-level security."""
from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None

SQL = Path(__file__).resolve().parents[1] / "sql"


def upgrade() -> None:
    raw = op.get_bind().connection.driver_connection   # psycopg: runs multi-statement scripts
    for name in ("0001_schema.sql", "0001_rls.sql"):
        raw.execute((SQL / name).read_text())


def downgrade() -> None:
    raise NotImplementedError("Restore from a backup instead of dropping business tables.")
