"""Integration test verifying a full graph run emits masked traces with zero document text."""

import io
import logging
import uuid

import pytest
from helpers import add_tenant, admin, run_async
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from PIL import Image, ImageDraw
from psycopg_pool import AsyncConnectionPool

from app.extraction.schema_llm import FieldRef, InvoiceRaw, LineItemRaw
from app.graph.builder import Policy, build_graph
from app.graph.services import GraphServices
from app.storage import LocalStorage

pytestmark = pytest.mark.integration


def _make_sentinel_png() -> bytes:
    img = Image.new("RGB", (600, 300), "white")
    draw = ImageDraw.Draw(img)
    draw.text((20, 20), "TAX INVOICE SENTINEL_OCR_BODY_TEXT 1000.00", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _SentinelModel:
    def with_structured_output(self, schema, include_raw=False, **kwargs):
        class _Runner:
            async def ainvoke(self, msgs):
                kwargs = {
                    f: FieldRef()
                    for f in InvoiceRaw.model_fields
                    if f not in ("line_items", "tax_lines")
                }
                kwargs["document_kind"] = FieldRef(value="tax_invoice")
                kwargs["supplier_name"] = FieldRef(value="SENTINEL_SUPPLIER_XYZ")
                kwargs["supplier_tax_id"] = FieldRef(value="1234567890101")
                kwargs["invoice_number"] = FieldRef(value="SENTINEL_INV_999")
                kwargs["invoice_date"] = FieldRef(value="2026-12-01")
                kwargs["currency"] = FieldRef(value="BDT")
                kwargs["subtotal"] = FieldRef(value="1000.00")
                kwargs["grand_total"] = FieldRef(value="1000.00")
                item_kwargs = {f: FieldRef() for f in LineItemRaw.model_fields}
                item_kwargs["description"] = FieldRef(value="Item A")
                item_kwargs["taxable_value"] = FieldRef(value="1000.00")
                parsed = InvoiceRaw(**kwargs, line_items=[LineItemRaw(**item_kwargs)], tax_lines=[])
                return {"raw": None, "parsed": parsed, "parsing_error": None} if include_raw else parsed

        return _Runner()


def test_tracing_end_to_end_run_contains_no_document_text(dsn, tmp_path, caplog):
    async def run():
        a = await admin(dsn)
        t = await add_tenant(a)
        doc_id = uuid.uuid4()
        storage = LocalStorage(tmp_path)
        file_key = f"{t}/{doc_id}/sentinel.png"
        storage.put_bytes(file_key, _make_sentinel_png(), "image/png")
        await a.execute(
            """INSERT INTO documents (id, tenant_id, sha256, file_key, source, status)
               VALUES (%s, %s, %s, %s, 'upload', 'QUEUED')""",
            (doc_id, t, doc_id.bytes, file_key),
        )
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            async with AsyncPostgresSaver.from_conn_string(dsn) as cp:
                await cp.setup()
                svc = GraphServices(pool, storage, _SentinelModel(), model_name="fake-model")
                graph = build_graph(svc, Policy(), cp)
                cfg = {"configurable": {"thread_id": f"{t}:{doc_id}:1"}}
                with caplog.at_level(logging.INFO):
                    await graph.ainvoke(
                        {"doc_id": str(doc_id), "tenant_id": str(t), "file_key": file_key, "run_no": 1},
                        cfg,
                        durability="sync",
                    )
        finally:
            await pool.close()

    run_async(run())

    trace_records = [r.getMessage() for r in caplog.records if r.name == "docint.trace"]
    assert len(trace_records) >= 4
    all_logs = "\n".join(r.getMessage() for r in caplog.records)
    for forbidden in ("SENTINEL_SUPPLIER_XYZ", "SENTINEL_INV_999", "SENTINEL_OCR_BODY_TEXT"):
        assert forbidden not in all_logs
