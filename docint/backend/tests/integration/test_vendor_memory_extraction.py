"""Integration tests for vendor lookup before extraction & escalation read (M9.3)."""

import json
import sys
from pathlib import Path

import pytest
from helpers import add_document, add_tenant, admin, run_async, scalar
from psycopg_pool import AsyncConnectionPool

from app.api.deps import tenant_tx
from app.extraction.schema_llm import FieldRef, InvoiceRaw
from app.graph.services import GraphServices
from app.reading.types import OcrDoc, OcrLine
from app.storage import LocalStorage
from app.vendor_memory import record_approved_corrections

EVALS_DIR = Path(__file__).resolve().parents[2] / "evals"
sys.path[:0] = [str(EVALS_DIR)]
from m9_3_vendor_memory_eval import run_comparison  # noqa: E402

pytestmark = pytest.mark.integration


def _raw_invoice(*, invoice_date: str, supplier_name: str) -> InvoiceRaw:
    ref = ["p1.1"]
    empty = FieldRef()
    return InvoiceRaw(
        document_kind=FieldRef(value="tax_invoice", evidence=ref),
        supplier_name=FieldRef(value=supplier_name, evidence=ref),
        supplier_tax_id=FieldRef(value="001234567-0101", evidence=ref),
        supplier_pan=empty,
        buyer_name=FieldRef(value="Buyer", evidence=ref),
        buyer_tax_id=empty,
        invoice_number=FieldRef(value="INV-93", evidence=ref),
        invoice_date=FieldRef(value=invoice_date, evidence=ref),
        due_date=empty,
        place_of_supply=empty,
        reverse_charge=empty,
        currency=FieldRef(value="BDT", evidence=ref),
        secondary_currency=empty,
        exchange_rate=empty,
        line_items=[],
        subtotal=FieldRef(value="100.00", evidence=ref),
        discount_total=empty,
        other_charges=empty,
        tax_lines=[],
        round_off=empty,
        grand_total=FieldRef(value="115.00", evidence=ref),
        amount_in_words=empty,
        bank_account=empty,
    )


class _RecordingModel:
    def __init__(self, tag: str) -> None:
        self.tag = tag
        self.seen_messages: list[list] = []

    def with_structured_output(self, schema, **kwargs):
        model_ref = self

        class _Bound:
            async def ainvoke(self, msgs):
                model_ref.seen_messages.append(msgs)
                user_text = msgs[-1][1]
                has_mem = "<vendor_memory_data>" in user_text
                return {
                    "parsed": _raw_invoice(
                        invoice_date="2026-12-10" if has_mem else "2026-01-01",
                        supplier_name="Acme BD Ltd" if has_mem else "Acme OCR",
                    ),
                    "raw": None,
                    "parsing_error": None,
                }

        return _Bound()


def test_vendor_memory_injected_before_extract_and_escalation_read(dsn, tmp_path):
    async def run() -> None:
        a = await admin(dsn)
        t = str(await add_tenant(a))
        d = str(await add_document(a, t))
        await a.close()

        storage = LocalStorage(tmp_path)
        ocr_key = f"{t}/{d}/ocr.json"
        ocr_doc = OcrDoc(
            lines=[
                OcrLine(
                    page=1,
                    line_id="p1.1",
                    text="MUSHAK 6.3 BIN 001234567-0101 Acme BD Ltd INV-93 2026-12-10 BDT 115.00",
                    bbox=(0.1, 0.1, 0.9, 0.2),
                    conf=0.99,
                    source="test",
                )
            ],
            page_count=1,
            source="test",
        )
        storage.put_bytes(
            ocr_key,
            json.dumps(
                {
                    "page_count": ocr_doc.page_count,
                    "source": ocr_doc.source,
                    "lines": [
                        {
                            "page": ln.page,
                            "line_id": ln.line_id,
                            "text": ln.text,
                            "bbox": list(ln.bbox),
                            "conf": ln.conf,
                            "source": ln.source,
                        }
                        for ln in ocr_doc.lines
                    ],
                }
            ).encode("utf-8"),
        )

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            async with tenant_tx(pool, t) as conn:
                await record_approved_corrections(
                    conn,
                    tenant_id=t,
                    supplier_tax_id="0012345670101",
                    supplier_name="Acme BD Ltd",
                    corrections=[
                        {
                            "field_path": "invoice_date",
                            "old_value": "2026-01-01",
                            "new_value": "2026-12-10",
                            "reason_code": "ocr_misread",
                        }
                    ],
                    schema_version="inv-1.0",
                    approved_by="reviewer-1",
                )

            primary = _RecordingModel("primary")
            escalated = _RecordingModel("escalated")
            svc = GraphServices(
                pool,
                storage,
                primary,
                model_name="fake-primary",
                escalation_model=escalated,
            )
            state = {"tenant_id": t, "doc_id": d, "run_no": 1, "ocr_key": ocr_key, "jurisdiction": "BD-VAT"}

            res_model = await svc.extract(state)
            assert res_model["extraction_id"]
            assert len(primary.seen_messages) == 1
            assert "<vendor_memory_data>" in primary.seen_messages[0][-1][1]
            assert "0012345670101" in primary.seen_messages[0][-1][1]

            res_esc = await svc.escalate_read(state)
            assert res_esc["extraction_id"]
            assert len(escalated.seen_messages) == 1
            assert "<vendor_memory_data>" in escalated.seen_messages[0][-1][1]
        finally:
            await pool.close()

        a = await admin(dsn)
        assert (
            await scalar(
                a, "SELECT count(*) FROM extractions WHERE document_id = %s AND stage = 'model'", (d,)
            )
            == 1
        )
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM extractions WHERE document_id = %s AND stage = 'escalated'",
                (d,),
            )
            == 1
        )
        await a.close()

    run_async(run())

    comp = run_comparison()
    assert comp["without_memory"]["critical_fields"] == "24/30 (80.0%)"
    assert comp["with_memory"]["critical_fields"] == "30/30 (100.0%)"
