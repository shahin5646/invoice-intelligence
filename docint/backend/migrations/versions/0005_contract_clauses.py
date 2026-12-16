"""Add contract_clauses table with tsvector, pgvector, and forced tenant RLS."""

from pathlib import Path

from alembic import op

revision = "0005"
down_revision = "0004"

SQL = Path(__file__).resolve().parents[1] / "sql"


def upgrade() -> None:
    raw = op.get_bind().connection.driver_connection
    raw.execute((SQL / "0005_contract_clauses.sql").read_text())


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS contract_clauses;")
