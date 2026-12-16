"""Integration tests for worker entry point, kill-and-resume, deadlines, and audit events."""

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fakes import Fake
from helpers import add_document, add_job, add_tenant, admin, run_async, scalar, worker
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from app.audit import write_audit_event
from app.graph.builder import Policy, build_graph
from app.jobs.worker import work_one

pytestmark = pytest.mark.integration


def test_killed_worker_resumes_same_document(dsn, tmp_path):
    async def setup_doc():
        a = await admin(dsn)
        t = await add_tenant(a)
        d = await add_document(a, t)
        await add_job(a, t, d, "process", f"kill-resume:{d}")
        await a.close()
        return str(t), str(d)

    tenant_id, doc_id = run_async(setup_doc())
    marker = tmp_path / "in_read.flag"

    child_code = f"""
import asyncio, sys
from pathlib import Path
import psycopg
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from app.graph.builder import Policy, build_graph
from app.jobs.worker import work_one

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

class HangingReadFake:
    async def preprocess(self, s):
        return {{}}
    async def read(self, s):
        Path({str(marker)!r}).write_text("reading", encoding="utf-8")
        await asyncio.sleep(30)
        return {{"ocr_key": "ocr/1"}}
    async def classify(self, s): return {{"doc_type": "invoice", "jurisdiction": "BD-VAT"}}
    async def extract(self, s): return {{"extraction_id": "e1"}}
    async def validate(self, s): return {{"verdict": {{"flags": [], "hard": False, "needs_approver": False}}}}
    async def escalate_read(self, s): return {{}}
    async def create_review_task(self, s, r, l): return "t1"
    async def load_outcome(self, tid):
        return {{"decision": "approve", "unresolved_hard": False, "needs_approver": False}}
    async def finalize(self, s): return True
    async def reject(self, s): pass
    async def quarantine(self, s, n, e): pass

async def main():
    async with AsyncPostgresSaver.from_conn_string({dsn!r}) as cp:
        await cp.setup()
        graph = build_graph(HangingReadFake(), Policy(), cp)
        conn = await psycopg.AsyncConnection.connect({dsn!r}, autocommit=True)
        await conn.execute("SET ROLE docint_worker")
        await work_one(conn, graph)

asyncio.run(main())
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")
    proc = subprocess.Popen([sys.executable, "-c", child_code], env=env)
    try:
        deadline = time.monotonic() + 15.0
        while not marker.exists() and time.monotonic() < deadline:
            assert proc.poll() is None, f"worker exited early with {proc.returncode}"
            time.sleep(0.1)
        assert marker.exists(), "worker never reached read node"
        proc.kill()
        proc.wait(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()

    async def resume_and_verify():
        a = await admin(dsn)
        assert await scalar(a, "SELECT status FROM jobs WHERE document_id = %s", (doc_id,)) == "running"
        assert await scalar(a, "SELECT attempts FROM jobs WHERE document_id = %s", (doc_id,)) == 1

        async with AsyncPostgresSaver.from_conn_string(dsn) as cp:
            fake = Fake()
            graph = build_graph(fake, Policy(), cp)
            w2 = await worker(dsn)
            try:
                assert await work_one(w2, graph) is True
            finally:
                await w2.close()

        # preprocess already checkpointed before kill, so w2 resumes at read
        assert "preprocess" not in fake.log
        assert fake.log[0] == "read"
        assert "create_review_task" in fake.log
        assert await scalar(a, "SELECT status FROM jobs WHERE document_id = %s", (doc_id,)) == "done"
        assert await scalar(a, "SELECT attempts FROM jobs WHERE document_id = %s", (doc_id,)) == 2
        await a.close()

    run_async(resume_and_verify())


def test_worker_job_deadline_requeues_job(dsn):
    class SlowFake(Fake):
        async def preprocess(self, s):
            await asyncio.sleep(1.0)
            return {}

    async def run():
        a = await admin(dsn)
        t = await add_tenant(a)
        d = await add_document(a, t)
        await add_job(a, t, d, "process", f"deadline:{d}")
        async with AsyncPostgresSaver.from_conn_string(dsn) as cp:
            await cp.setup()
            graph = build_graph(SlowFake(), Policy(), cp)
            w = await worker(dsn)
            try:
                assert await work_one(w, graph, job_deadline=0.1) is True
            finally:
                await w.close()
        assert await scalar(a, "SELECT status FROM jobs WHERE document_id = %s", (d,)) == "queued"
        assert await scalar(a, "SELECT last_error FROM jobs WHERE document_id = %s", (d,)) == "TimeoutError"
        await a.close()

    run_async(run())


def test_worker_audit_event_writer_dedup_and_events(dsn):
    async def run():
        a = await admin(dsn)
        t = await add_tenant(a)
        d = await add_document(a, t)
        async with a.transaction():
            await a.execute("SELECT set_config('app.tenant_id', %s, true)", (str(t),))
            await write_audit_event(
                a,
                tenant_id=str(t),
                actor_type="user",
                actor_id="u-1",
                action="document.received",
                document_id=str(d),
                payload={"source": "upload"},
                dedup_key=f"recv:{d}",
            )
            await write_audit_event(
                a,
                tenant_id=str(t),
                actor_type="user",
                actor_id="u-1",
                action="document.received",
                document_id=str(d),
                payload={"source": "upload"},
                dedup_key=f"recv:{d}",
            )
            await write_audit_event(
                a,
                tenant_id=str(t),
                actor_type="model",
                actor_id="gpt-5-mini",
                action="extraction.created",
                document_id=str(d),
                payload={
                    "model": "gpt-5-mini",
                    "prompt_version": "invoice_v1",
                    "schema_version": "inv-1.0",
                },
                dedup_key=f"ext:{d}",
            )
        count = await scalar(a, "SELECT count(*) FROM audit_log WHERE document_id = %s", (d,))
        assert count == 2
        await a.close()

    run_async(run())
