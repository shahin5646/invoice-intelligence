from pathlib import Path

import pytest
from helpers import add_document, add_tenant, admin, run_async, scalar
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg_pool import AsyncConnectionPool

from app.extraction.schema_llm import FieldRef, InvoiceRaw, LineItemRaw, TaxLineRaw
from app.graph.builder import Policy, build_graph
from app.graph.runner import run_job
from app.graph.services import GraphServices
from app.storage import LocalStorage

pytestmark = pytest.mark.integration
SAMPLES_DIR = Path(__file__).resolve().parents[3] / "data" / "samples"


class _FakeModel:
    """Deterministic structured model returning S05 BD-VAT fields with matching line IDs."""

    def with_structured_output(self, schema, include_raw):
        return self

    async def ainvoke(self, messages):
        text = messages[1][1]
        lines = {}
        for raw_ln in text.splitlines():
            if raw_ln.startswith("p1."):
                lid, _, body = raw_ln.partition(" ")
                lines[lid] = body

        def find(needle):
            return [lid for lid, body in lines.items() if needle in body][:1]

        kwargs = {f: FieldRef() for f in InvoiceRaw.model_fields if f not in ("line_items", "tax_lines")}
        kwargs["document_kind"] = FieldRef(value="TAX INVOICE", evidence=find("TAX INVOICE"))
        kwargs["supplier_name"] = FieldRef(
            value="Sample Supplier 05 (fictional)", evidence=find("Sample Supplier 05")
        )
        kwargs["supplier_tax_id"] = FieldRef(value="0000000000101", evidence=find("0000000000101"))
        kwargs["invoice_number"] = FieldRef(value="SYN/26-27/0005", evidence=find("SYN/26-27/0005"))
        kwargs["invoice_date"] = FieldRef(value="11/10/2026", evidence=find("11/10/2026"))
        kwargs["currency"] = FieldRef(value="BDT", evidence=find("BDT"))
        kwargs["subtotal"] = FieldRef(value="20,000.00", evidence=find("20,000.00"))
        kwargs["grand_total"] = FieldRef(value="23,000.00", evidence=find("23,000.00"))

        item_kwargs = {f: FieldRef() for f in LineItemRaw.model_fields}
        item_kwargs["description"] = FieldRef(value="Sample goods", evidence=find("Sample goods"))
        item_kwargs["taxable_value"] = FieldRef(value="20,000.00", evidence=find("20,000.00"))

        tax_kwargs = {f: FieldRef() for f in TaxLineRaw.model_fields}
        tax_kwargs["label"] = FieldRef(value="VAT", evidence=find("VAT"))
        tax_kwargs["rate"] = FieldRef(value="15", evidence=find("15%"))
        tax_kwargs["amount"] = FieldRef(value="3,000.00", evidence=find("3,000.00"))

        inv = InvoiceRaw(
            **kwargs,
            line_items=[LineItemRaw(**item_kwargs)],
            tax_lines=[TaxLineRaw(**tax_kwargs)],
        )
        return {"parsed": inv, "parsing_error": None, "raw": None}


def test_real_services_idempotency_and_graph_end_to_end(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t = await add_tenant(a)
        d = await add_document(a, t)
        file_key = f"{t}/{d}/S05.pdf"
        storage = LocalStorage(tmp_path / "obj")
        storage.put_bytes(file_key, (SAMPLES_DIR / "S05.pdf").read_bytes(), "application/pdf")

        async with AsyncConnectionPool(dsn, open=False) as pool:
            await pool.open()
            svc = GraphServices(pool, storage, model=_FakeModel(), model_name="fake-s05")
            state = {"doc_id": str(d), "tenant_id": str(t), "file_key": file_key, "run_no": 1}

            # Every writing step run twice produces one row (idempotent).
            await svc.preprocess(state)
            r1 = await svc.read(state)
            r2 = await svc.read(state)
            assert r1 == r2
            state.update(r1)

            c1 = await svc.classify(state)
            c2 = await svc.classify(state)
            assert c1 == c2 and c1["doc_type"] == "invoice" and c1["jurisdiction"] == "BD-VAT"
            state.update(c1)

            e1 = await svc.extract(state)
            e2 = await svc.extract(state)
            assert e1 == e2
            assert await scalar(a, "SELECT count(*) FROM extractions") == 1
            assert await scalar(a, "SELECT count(*) FROM audit_log WHERE action = 'extraction.created'") == 1
            state.update(e1)

            v1 = await svc.validate(state)
            v2 = await svc.validate(state)
            assert v1 == v2 and not v1["verdict"]["hard"]
            state.update(v1)

            tid1 = await svc.create_review_task(state, round_=1, level=1)
            tid2 = await svc.create_review_task(state, round_=1, level=1)
            assert tid1 == tid2
            assert await scalar(a, "SELECT count(*) FROM review_tasks") == 1

            assert await svc.finalize(state) is True
            assert await svc.finalize(state) is True
            assert await scalar(a, "SELECT count(*) FROM invoice_keys") == 1
            assert await scalar(a, "SELECT count(*) FROM audit_log WHERE action = 'document.approved'") == 1

            # Reject & quarantine run twice -> 1 audit row each.
            d2 = await add_document(a, t)
            s2 = {"doc_id": str(d2), "tenant_id": str(t), "file_key": file_key, "run_no": 1}
            await svc.reject(s2)
            await svc.reject(s2)
            assert await scalar(a, "SELECT count(*) FROM audit_log WHERE document_id = %s", (d2,)) == 1
            await svc.quarantine(s2, "read", "RuntimeError('bad')")
            await svc.quarantine(s2, "read", "RuntimeError('bad')")
            assert await scalar(a, "SELECT count(*) FROM audit_log WHERE document_id = %s", (d2,)) == 2

            # Full LangGraph run with real GraphServices pausing at review and resuming to approve.
            t2 = await add_tenant(a)
            d3 = await add_document(a, t2)
            k3 = f"{t2}/{d3}/S05.pdf"
            storage.put_bytes(k3, (SAMPLES_DIR / "S05.pdf").read_bytes(), "application/pdf")
            async with AsyncPostgresSaver.from_conn_string(dsn) as cp:
                await cp.setup()
                graph = build_graph(svc, Policy(), cp)
                job_proc = {
                    "document_id": str(d3),
                    "tenant_id": str(t2),
                    "run_no": 1,
                    "kind": "process",
                    "payload": {},
                }
                await run_job(
                    graph,
                    job_proc,
                    {"file_key": k3, "status": "PROCESSING", "current_run": 1},
                )
                assert await scalar(a, "SELECT status FROM documents WHERE id = %s", (d3,)) == "NEEDS_REVIEW"
                task_id = await scalar(a, "SELECT id::text FROM review_tasks WHERE document_id = %s", (d3,))
                await a.execute(
                    "UPDATE review_tasks SET decision = 'approve', status = 'resolved' WHERE id = %s",
                    (task_id,),
                )
                await run_job(
                    graph,
                    {
                        "document_id": str(d3),
                        "tenant_id": str(t2),
                        "run_no": 1,
                        "kind": "resume",
                        "payload": {"task_id": task_id},
                    },
                    {"file_key": k3, "status": "NEEDS_REVIEW", "current_run": 1},
                )
                assert await scalar(a, "SELECT status FROM documents WHERE id = %s", (d3,)) == "APPROVED"

        await a.close()

    run_async(run())
