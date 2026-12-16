"""500-file batch reliability and throughput test with injected failures (M7.5)."""

import asyncio
import hashlib
import time
import uuid
from collections import Counter
from pathlib import Path

import psycopg
import pytest
from helpers import add_tenant, admin, run_async, scalar
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from app.graph.builder import Policy, build_graph
from app.jobs.worker import work_one

pytestmark = pytest.mark.integration

REPORT_PATH = (
    Path(__file__).resolve().parents[2] / "evals" / "results" / "m7_5_batch_500_report.md"
)

TOTAL_DOCS = 500
TRANSIENT_EXTRACT_COUNT = 50
TRANSIENT_FINALIZE_COUNT = 25
POISON_COUNT = 10
CONCURRENCY = 8


class Batch500Fake:
    def __init__(
        self,
        *,
        transient_extract: set[str],
        transient_finalize: set[str],
        poison_docs: set[str],
    ) -> None:
        self.transient_extract = set(transient_extract)
        self.transient_finalize = set(transient_finalize)
        self.poison_docs = set(poison_docs)
        self.finalize_success_counts: Counter[str] = Counter()

    async def preprocess(self, s):
        return {}

    async def read(self, s):
        return {"ocr_key": f"ocr/{s['doc_id']}"}

    async def classify(self, s):
        return {"doc_type": "invoice", "jurisdiction": "BD-VAT"}

    async def extract(self, s):
        doc_id = s["doc_id"]
        if doc_id in self.transient_extract:
            self.transient_extract.remove(doc_id)
            raise TimeoutError("Injected transient extract timeout")
        return {"extraction_id": f"ext-{doc_id}"}

    async def validate(self, s):
        return {"verdict": {"flags": [], "hard": False, "needs_approver": False}}

    async def escalate_read(self, s):
        return {}

    async def create_review_task(self, s, round_, level):
        return f"{s['doc_id']}:{round_}"

    async def load_outcome(self, task_id):
        return {"decision": "approve", "unresolved_hard": False, "needs_approver": False}

    async def finalize(self, s):
        doc_id = s["doc_id"]
        if doc_id in self.poison_docs:
            raise RuntimeError("Injected poison failure")
        if doc_id in self.transient_finalize:
            self.transient_finalize.remove(doc_id)
            raise ConnectionError("Injected transient finalize failure")
        self.finalize_success_counts[doc_id] += 1
        return True

    async def reject(self, s):
        pass

    async def quarantine(self, s, node, exc):
        pass


def test_500_file_batch_with_injected_failures_loses_nothing(dsn):
    async def run() -> dict:
        a = await admin(dsn)
        tenant_id = str(await add_tenant(a))
        doc_ids: list[str] = []
        for i in range(TOTAL_DOCS):
            doc_id = str(uuid.uuid4())
            doc_ids.append(doc_id)
            sha = hashlib.sha256(f"batch-500-{i}".encode("utf-8")).digest()
            await a.execute(
                """INSERT INTO documents (id, tenant_id, sha256, file_key, source, status)
                   VALUES (%s, %s, %s, %s, 'batch', 'QUEUED')""",
                (doc_id, tenant_id, sha, f"{tenant_id}/{doc_id}/doc.pdf"),
            )
            await a.execute(
                """INSERT INTO jobs (tenant_id, document_id, run_no, kind, dedup_key, max_attempts)
                   VALUES (%s, %s, 1, 'process', %s, 3)""",
                (tenant_id, doc_id, f"process:{doc_id}:1"),
            )
        await a.close()

        transient_extract = set(doc_ids[:TRANSIENT_EXTRACT_COUNT])
        transient_finalize = set(
            doc_ids[TRANSIENT_EXTRACT_COUNT : TRANSIENT_EXTRACT_COUNT + TRANSIENT_FINALIZE_COUNT]
        )
        poison_docs = set(doc_ids[-POISON_COUNT:])

        svc = Batch500Fake(
            transient_extract=transient_extract,
            transient_finalize=transient_finalize,
            poison_docs=poison_docs,
        )

        t0 = time.monotonic()
        async with AsyncPostgresSaver.from_conn_string(dsn) as cp:
            await cp.setup()
            graph = build_graph(svc, Policy(auto_approve=True), cp, backoff=0.01)

            conns = [await psycopg.AsyncConnection.connect(dsn, autocommit=True) for _ in range(CONCURRENCY)]
            for c in conns:
                await c.execute("SET ROLE docint_worker")

            try:
                async def drain_slot(conn):
                    while await work_one(conn, graph):
                        pass

                # Round 1 + immediate retry rounds (clear backoff delay in test to avoid waiting 30s+)
                for _ in range(4):
                    await asyncio.gather(*(drain_slot(c) for c in conns))
                    adm = await admin(dsn)
                    await adm.execute(
                        "UPDATE jobs SET available_at = now() WHERE status = 'queued'"
                    )
                    remaining = await scalar(
                        adm, "SELECT count(*) FROM jobs WHERE status IN ('queued', 'running')"
                    )
                    await adm.close()
                    if remaining == 0:
                        break
            finally:
                for c in conns:
                    await c.close()

        elapsed = time.monotonic() - t0
        docs_per_hour = round((TOTAL_DOCS / elapsed) * 3600, 1)

        a = await admin(dsn)
        done_count = await scalar(
            a, "SELECT count(*) FROM jobs WHERE tenant_id = %s AND status = 'done'", (tenant_id,)
        )
        dead_count = await scalar(
            a, "SELECT count(*) FROM jobs WHERE tenant_id = %s AND status = 'dead'", (tenant_id,)
        )
        queued_count = await scalar(
            a,
            "SELECT count(*) FROM jobs WHERE tenant_id = %s AND status IN ('queued', 'running')",
            (tenant_id,),
        )
        quarantined_count = await scalar(
            a,
            "SELECT count(*) FROM documents WHERE tenant_id = %s AND status = 'QUARANTINED'",
            (tenant_id,),
        )
        await a.close()

        expected_done = TOTAL_DOCS - POISON_COUNT
        assert done_count == expected_done
        assert dead_count == POISON_COUNT
        assert queued_count == 0
        assert quarantined_count == POISON_COUNT
        assert len(svc.finalize_success_counts) == expected_done
        assert all(cnt == 1 for cnt in svc.finalize_success_counts.values())

        return {
            "elapsed": round(elapsed, 2),
            "docs_per_hour": docs_per_hour,
            "done": done_count,
            "dead": dead_count,
            "double_processed": sum(1 for c in svc.finalize_success_counts.values() if c > 1),
            "lost": TOTAL_DOCS - (done_count + dead_count),
        }

    metrics = run_async(run())
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(
        "\n".join(
            [
                "# M7.5 500-File Batch Reliability & Throughput Report",
                "",
                f"- **Total documents:** `{TOTAL_DOCS}` (`{CONCURRENCY}` concurrent worker slots)",
                (
                    "- **Injected transient extract failures (recovered in-graph):** "
                    f"`{TRANSIENT_EXTRACT_COUNT}`"
                ),
                (
                    "- **Injected transient finalize failures (recovered via job retry):** "
                    f"`{TRANSIENT_FINALIZE_COUNT}`"
                ),
                f"- **Injected poison failures (dead-lettered after 3 attempts):** `{POISON_COUNT}`",
                f"- **Completed (`done`):** `{metrics['done']}`",
                f"- **Dead-lettered (`dead` / `QUARANTINED`):** `{metrics['dead']}`",
                f"- **Lost documents:** `{metrics['lost']}`",
                f"- **Double-processed documents:** `{metrics['double_processed']}`",
                f"- **Elapsed time:** `{metrics['elapsed']}s`",
                (
                    "- **Measured queue+graph throughput (deterministic fake model):** "
                    f"`{metrics['docs_per_hour']}` docs/hour"
                ),
                (
                    "- **Model provider rate-limit note:** Production throughput with "
                    "`gpt-5.4-mini-2026-03-17` is additionally bounded by the configured "
                    "OpenAI tier RPM/TPM limits (`TBD: owner` tier)."
                ),
                "",
            ]
        ),
        encoding="utf-8",
    )
