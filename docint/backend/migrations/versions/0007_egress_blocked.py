"""Add EGRESS_BLOCKED to documents.status CHECK constraint."""

from pathlib import Path

from alembic import op

revision = "0007"
down_revision = "0006"

SQL = Path(__file__).resolve().parents[1] / "sql"


def upgrade() -> None:
    raw = op.get_bind().connection.driver_connection
    raw.execute((SQL / "0007_egress_blocked.sql").read_text())


def downgrade() -> None:
    op.execute("UPDATE documents SET status = 'QUARANTINED' WHERE status = 'EGRESS_BLOCKED';")
    op.execute("ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_status_check;")
    op.execute(
        """ALTER TABLE documents
           ADD CONSTRAINT documents_status_check CHECK (
             status IN (
               'AWAITING_UPLOAD',
               'QUEUED',
               'PROCESSING',
               'NEEDS_REVIEW',
               'APPROVED',
               'REJECTED',
               'QUARANTINED'
             )
           );"""
    )
