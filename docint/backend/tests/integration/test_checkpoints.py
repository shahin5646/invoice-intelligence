import uuid

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from helpers import add_tenant, admin, run_async, scalar
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.graph.checkpoints import CHECKPOINT_TABLES, prune_expired_checkpoints

pytestmark = [pytest.mark.integration, pytest.mark.security]


def test_checkpoint_migration_grants_worker_only(dsn, monkeypatch):
    # Run Alembic upgrade head on a fresh database to prove 0001 + 0002 work end-to-end.
    fresh_db = f"docint_mig_{uuid.uuid4().hex[:12]}"
    pg_url = make_conninfo(dsn, dbname="postgres")
    with psycopg.connect(pg_url, autocommit=True) as adm:
        adm.execute(f'CREATE DATABASE "{fresh_db}"')
    info = conninfo_to_dict(dsn)
    fresh_url = f"postgresql://{info['user']}:{info['password']}@{info['host']}:{info['port']}/{fresh_db}"

    try:
        cfg = Config("alembic.ini")
        monkeypatch.setenv("DATABASE_URL", fresh_url)
        command.upgrade(cfg, "head")

        async def run():
            a = await admin(fresh_url)
            for role in ("docint_api", "docint_publisher"):
                for tbl in CHECKPOINT_TABLES:
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        async with a.transaction():
                            await a.execute(f"SET LOCAL ROLE {role}")
                            await a.execute(f"SELECT count(*) FROM {tbl}")

            async with a.transaction():
                await a.execute("SET LOCAL ROLE docint_worker")
                assert await scalar(a, "SELECT count(*) FROM checkpoints") == 0
            await a.close()

        run_async(run())
    finally:
        with psycopg.connect(pg_url, autocommit=True) as adm:
            adm.execute(f'DROP DATABASE "{fresh_db}" WITH (FORCE)')


def test_checkpoint_retention_30_days(dsn):
    async def run():
        a = await admin(dsn)
        async with AsyncPostgresSaver.from_conn_string(dsn) as cp:
            await cp.setup()

        t = await add_tenant(a)
        doc_old = uuid.uuid4()
        doc_recent = uuid.uuid4()
        doc_review = uuid.uuid4()

        for doc_id, status, age_days in (
            (doc_old, "APPROVED", 35),
            (doc_recent, "APPROVED", 5),
            (doc_review, "NEEDS_REVIEW", 45),
        ):
            await a.execute(
                """INSERT INTO documents (id, tenant_id, sha256, file_key, source, status, created_at)
                   VALUES (%s, %s, %s, 'k', 'upload', %s, now() - make_interval(days => %s))""",
                (doc_id, t, doc_id.bytes, status, age_days),
            )
            tid = f"{t}:{doc_id}:1"
            await a.execute(
                "INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id, checkpoint) "
                "VALUES (%s, '', 'cp1', '{}'::jsonb)",
                (tid,),
            )
            await a.execute(
                "INSERT INTO checkpoint_blobs (thread_id, checkpoint_ns, channel, version, type) "
                "VALUES (%s, '', 'ch', '1', 'empty')",
                (tid,),
            )
            await a.execute(
                "INSERT INTO checkpoint_writes "
                "(thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, blob) "
                "VALUES (%s, '', 'cp1', 't1', 0, 'ch', '\\x00'::bytea)",
                (tid,),
            )

        deleted = await prune_expired_checkpoints(a, retention_days=30)
        assert deleted == 1
        assert await scalar(a, "SELECT count(*) FROM checkpoints") == 2
        assert await scalar(a, "SELECT count(*) FROM checkpoint_blobs") == 2
        assert await scalar(a, "SELECT count(*) FROM checkpoint_writes") == 2
        await a.close()

    run_async(run())
