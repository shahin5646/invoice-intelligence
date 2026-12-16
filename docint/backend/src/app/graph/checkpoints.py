"""LangGraph checkpoint table grants and 30-day post-final-status retention cleanup."""
from langgraph.checkpoint.postgres import PostgresSaver

CHECKPOINT_TABLES = (
    "checkpoint_migrations",
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
)

GRANTS_SQL = """
REVOKE ALL ON checkpoint_migrations, checkpoints, checkpoint_blobs, checkpoint_writes
  FROM PUBLIC, docint_api, docint_publisher;
GRANT SELECT, INSERT, UPDATE, DELETE
  ON checkpoint_migrations, checkpoints, checkpoint_blobs, checkpoint_writes
  TO docint_worker;
"""


def setup_checkpoints(sync_autocommit_conn) -> None:
    """Create LangGraph checkpoint tables via PostgresSaver.setup() and grant to docint_worker only."""
    PostgresSaver(sync_autocommit_conn).setup()
    sync_autocommit_conn.execute(GRANTS_SQL)


async def prune_expired_checkpoints(conn, retention_days: int = 30) -> int:
    """Delete checkpoints for documents in a final status (APPROVED/REJECTED) older than retention_days."""
    # Delete from checkpoints, checkpoint_blobs, and checkpoint_writes for expired final threads.
    # Never delete paused/active documents (NEEDS_REVIEW, PROCESSING, QUEUED, QUARANTINED).
    sql = """
    WITH expired_prefixes AS (
      SELECT d.tenant_id::text || ':' || d.id::text || ':' AS prefix
      FROM documents d
      WHERE d.status IN ('APPROVED', 'REJECTED')
        AND COALESCE(
          (SELECT MAX(a.ts) FROM audit_log a
           WHERE a.document_id = d.id AND a.action IN ('document.approved', 'document.rejected')),
          d.created_at
        ) < now() - make_interval(days => %s)
    ),
    del_writes AS (
      DELETE FROM checkpoint_writes w
      USING expired_prefixes e
      WHERE starts_with(w.thread_id, e.prefix)
    ),
    del_blobs AS (
      DELETE FROM checkpoint_blobs b
      USING expired_prefixes e
      WHERE starts_with(b.thread_id, e.prefix)
    ),
    del_cp AS (
      DELETE FROM checkpoints c
      USING expired_prefixes e
      WHERE starts_with(c.thread_id, e.prefix)
      RETURNING c.thread_id
    )
    SELECT count(*) FROM del_cp
    """
    row = await (await conn.execute(sql, (retention_days,))).fetchone()
    return int(row[0]) if row else 0
