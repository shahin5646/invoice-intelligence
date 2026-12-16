"""Postgres work queue. A session advisory lock per document is held while a job runs.
A dead worker loses its connection, which frees the lock, so its job is picked up again.
Needs a dedicated autocommit connection (not a transaction-mode pooler)."""
from psycopg import AsyncConnection
from psycopg.rows import dict_row

LOCK_KEY = "hashtextextended(%s::text, 0)"
CLAIM_WINDOW = 500   # must exceed the number of jobs that can run at once across all workers

async def claim(conn: AsyncConnection) -> dict | None:
    cur = conn.cursor(row_factory=dict_row)
    await cur.execute("""
        SELECT id, document_id FROM jobs j
        WHERE status IN ('queued','running') AND available_at <= now()
          AND NOT EXISTS (SELECT 1 FROM jobs o WHERE o.document_id = j.document_id
                          AND o.id < j.id AND o.status IN ('queued','running'))
        ORDER BY priority, id LIMIT %s""", (CLAIM_WINDOW,))
    for cand in await cur.fetchall():
        await cur.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY}) AS ok", (cand["document_id"],))
        if not (await cur.fetchone())["ok"]:
            continue                                      # another worker is running this document
        await cur.execute("""
            UPDATE jobs SET status = 'running', attempts = attempts + 1
            WHERE id = %s AND status IN ('queued','running') AND available_at <= now()
            RETURNING *""", (cand["id"],))
        job = await cur.fetchone()
        if job and job["attempts"] <= job["max_attempts"]:
            return job
        if job:                                           # keeps killing workers: stop retrying
            await give_up(conn, job)
        await release(conn, cand["document_id"])
    return None

async def give_up(conn: AsyncConnection, job: dict) -> None:
    async with conn.transaction():
        await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(job["tenant_id"]),))
        await conn.execute("UPDATE jobs SET status = 'dead' WHERE id = %s", (job["id"],))
        await conn.execute("UPDATE documents SET status = 'QUARANTINED' WHERE id = %s", (job["document_id"],))

async def release(conn: AsyncConnection, document_id) -> None:
    await conn.execute(f"SELECT pg_advisory_unlock({LOCK_KEY})", (document_id,))

async def finish(conn: AsyncConnection, job: dict, error: str | None = None) -> None:
    if error is None:
        await conn.execute("UPDATE jobs SET status = 'done' WHERE id = %s", (job["id"],))
    elif job["attempts"] >= job["max_attempts"]:
        await give_up(conn, job)
        await conn.execute("UPDATE jobs SET last_error = %s WHERE id = %s", (error, job["id"]))
    else:
        await conn.execute("""
            UPDATE jobs SET last_error = %s, status = 'queued',
              available_at = now() + make_interval(secs => 30 * power(2, attempts - 1))
            WHERE id = %s""", (error, job["id"]))
    await release(conn, job["document_id"])
