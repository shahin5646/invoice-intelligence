"""Add upload_batch_id and filename columns to documents."""

from pathlib import Path

from alembic import op

revision = "0008"
down_revision = "0007"

SQL = Path(__file__).resolve().parents[1] / "sql"


def upgrade() -> None:
    raw = op.get_bind().connection.driver_connection
    raw.execute((SQL / "0008_upload_batches.sql").read_text())


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_documents_tenant_batch;")
    op.execute(
        """ALTER TABLE documents
           DROP COLUMN IF EXISTS filename,
           DROP COLUMN IF EXISTS upload_batch_id;"""
    )
