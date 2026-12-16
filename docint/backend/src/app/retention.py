"""Scheduled retention purge for abandoned uploads, expired documents, and checkpoints (P2.3)."""
import asyncio
import logging
from contextlib import suppress

from psycopg_pool import AsyncConnectionPool

from app.core.config import load as load_settings
from app.graph.checkpoints import prune_expired_checkpoints
from app.storage import ObjectStorage, build_storage

logger = logging.getLogger(__name__)


async def _delete_document_rows(conn, doc_ids: list) -> None:
    if not doc_ids:
        return
    await conn.execute(
        """DELETE FROM corrections WHERE review_task_id IN (
             SELECT id FROM review_tasks WHERE document_id = ANY(%s)
           )""",
        (doc_ids,),
    )
    await conn.execute("DELETE FROM outbox WHERE document_id = ANY(%s)", (doc_ids,))
    await conn.execute("DELETE FROM review_tasks WHERE document_id = ANY(%s)", (doc_ids,))
    await conn.execute("DELETE FROM invoice_keys WHERE document_id = ANY(%s)", (doc_ids,))
    await conn.execute("DELETE FROM extractions WHERE document_id = ANY(%s)", (doc_ids,))
    await conn.execute("DELETE FROM jobs WHERE document_id = ANY(%s)", (doc_ids,))
    with suppress(Exception):
        await conn.execute("DELETE FROM contract_clauses WHERE document_id = ANY(%s)", (doc_ids,))
    await conn.execute("DELETE FROM documents WHERE id = ANY(%s)", (doc_ids,))


def _delete_document_objects(storage: ObjectStorage, tenant_id: str, doc_id: str, file_key: str) -> None:
    with suppress(Exception):
        storage.delete_object(file_key)
    for page_no in range(1, 16):
        with suppress(Exception):
            storage.delete_object(f"{tenant_id}/{doc_id}/pages/p{page_no}.png")


async def purge_abandoned_uploads(
    conn, storage: ObjectStorage, *, abandoned_hours: int = 24
) -> int:
    """Purge AWAITING_UPLOAD documents older than abandoned_hours and their objects."""
    rows = await (
        await conn.execute(
            """SELECT id, tenant_id, file_key
               FROM documents
               WHERE status = 'AWAITING_UPLOAD'
                 AND created_at < now() - make_interval(hours => %s)""",
            (abandoned_hours,),
        )
    ).fetchall()
    if not rows:
        return 0
    doc_ids = [r[0] if isinstance(r, tuple) else r["id"] for r in rows]
    for r in rows:
        doc_id = str(r[0] if isinstance(r, tuple) else r["id"])
        tenant_id = str(r[1] if isinstance(r, tuple) else r["tenant_id"])
        file_key = str(r[2] if isinstance(r, tuple) else r["file_key"])
        _delete_document_objects(storage, tenant_id, doc_id, file_key)
    await _delete_document_rows(conn, doc_ids)
    return len(doc_ids)


async def purge_expired_documents(
    conn, storage: ObjectStorage, *, retention_days: int = 30
) -> int:
    """Purge final-state documents (APPROVED/REJECTED/QUARANTINED) older than retention_days."""
    rows = await (
        await conn.execute(
            """SELECT id, tenant_id, file_key
               FROM documents
               WHERE status IN ('APPROVED', 'REJECTED', 'QUARANTINED')
                 AND created_at < now() - make_interval(days => %s)""",
            (retention_days,),
        )
    ).fetchall()
    if not rows:
        return 0
    doc_ids = [r[0] if isinstance(r, tuple) else r["id"] for r in rows]
    for r in rows:
        doc_id = str(r[0] if isinstance(r, tuple) else r["id"])
        tenant_id = str(r[1] if isinstance(r, tuple) else r["tenant_id"])
        file_key = str(r[2] if isinstance(r, tuple) else r["file_key"])
        _delete_document_objects(storage, tenant_id, doc_id, file_key)
    await _delete_document_rows(conn, doc_ids)
    return len(doc_ids)


async def purge_revoked_tokens(conn) -> int:
    """Purge expired JWT revocation entries from revoked_tokens."""
    with suppress(Exception):
        cur = await conn.execute(
            "DELETE FROM revoked_tokens WHERE expires_at < now() RETURNING jti"
        )
        rows = await cur.fetchall()
        return len(rows)
    return 0


async def run_retention_purge(
    pool: AsyncConnectionPool,
    storage: ObjectStorage,
    *,
    retention_days: int = 30,
    abandoned_hours: int = 24,
) -> dict[str, int]:
    """Run all retention cleanups in a single transaction."""
    async with pool.connection() as conn:
        async with conn.transaction():
            abandoned = await purge_abandoned_uploads(
                conn, storage, abandoned_hours=abandoned_hours
            )
            checkpoints = await prune_expired_checkpoints(conn, retention_days=retention_days)
            expired = await purge_expired_documents(
                conn, storage, retention_days=retention_days
            )
            revoked = await purge_revoked_tokens(conn)
    return {
        "abandoned_purged": abandoned,
        "checkpoints_purged": checkpoints,
        "expired_purged": expired,
        "revoked_tokens_purged": revoked,
    }


async def main() -> None:
    settings = load_settings()
    storage = build_storage(settings)
    pool = AsyncConnectionPool(settings.database_url, open=False)
    await pool.open()
    try:
        counts = await run_retention_purge(
            pool,
            storage,
            retention_days=settings.retention_days,
            abandoned_hours=settings.abandoned_upload_hours,
        )
        logger.info("retention purge complete: %s", counts)
    finally:
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
