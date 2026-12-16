"""Add DEMO_SKIPPED and skipped_demo status values for demo outbox."""

from pathlib import Path

from alembic import op

revision = "0009"
down_revision = "0008"

SQL = Path(__file__).resolve().parents[1] / "sql"


def upgrade() -> None:
    raw = op.get_bind().connection.driver_connection
    raw.execute((SQL / "0009_demo_skipped_status.sql").read_text())


def downgrade() -> None:
    op.execute("ALTER TABLE outbox DROP CONSTRAINT IF EXISTS outbox_status_check;")
    op.execute(
        """ALTER TABLE outbox
           ADD CONSTRAINT outbox_status_check
           CHECK (status IN ('pending', 'sending', 'sent', 'failed', 'dead'));"""
    )
    op.execute("ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_sync_status_check;")
    op.execute(
        """ALTER TABLE documents
           ADD CONSTRAINT documents_sync_status_check
           CHECK (sync_status IN ('NONE', 'PENDING', 'SYNCED', 'FAILED'));"""
    )
