import asyncio
import sys
import uuid

import psycopg


def run_async(coro):
    """Run an async test coroutine with SelectorEventLoop on Windows for psycopg compatibility."""
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    return asyncio.run(coro, loop_factory=loop_factory)


async def admin(dsn):
    return await psycopg.AsyncConnection.connect(dsn, autocommit=True)


async def worker(dsn):
    conn = await admin(dsn)
    await conn.execute("SET ROLE docint_worker")
    return conn


async def add_tenant(conn):
    tenant = uuid.uuid4()
    await conn.execute("INSERT INTO tenants VALUES (%s, 't')", (tenant,))
    return tenant


async def add_document(conn, tenant):
    doc = uuid.uuid4()
    await conn.execute("""INSERT INTO documents (id, tenant_id, sha256, file_key, source, status)
        VALUES (%s, %s, %s, 'k', 'upload', 'QUEUED')""", (doc, tenant, doc.bytes))
    return doc


async def add_job(conn, tenant, doc, kind, key, task=None):
    await conn.execute("""INSERT INTO jobs (tenant_id, document_id, run_no, kind, dedup_key, payload)
        VALUES (%s, %s, 1, %s, %s, jsonb_build_object('task_id', %s::text))""",
        (tenant, doc, kind, key, task))


async def scalar(conn, sql, params=()):
    return (await (await conn.execute(sql, params)).fetchone())[0]
