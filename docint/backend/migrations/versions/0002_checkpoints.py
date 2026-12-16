"""Create LangGraph checkpoint tables and grant access to docint_worker only."""
from alembic import op

from app.graph.checkpoints import setup_checkpoints

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    raw = op.get_bind().connection.driver_connection
    with op.get_context().autocommit_block():
        prev_autocommit = raw.autocommit
        raw.autocommit = True
        try:
            setup_checkpoints(raw)
        finally:
            raw.autocommit = prev_autocommit


def downgrade() -> None:
    raise NotImplementedError("Restore from a backup instead of dropping checkpoint tables.")
