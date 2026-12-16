"""Tests for vendor_profiles, vendor_aliases, V16 rule, and correction-driven vendor memory (M9.1)."""

import json
import uuid
from datetime import date

import httpx
import pytest
from helpers import add_document, add_tenant, admin, run_async, scalar
from psycopg_pool import AsyncConnectionPool

from app.api.auth import sign_token
from app.api.deps import tenant_tx
from app.api.main import create_app
from app.core.config import Settings
from app.extraction.normalize import Invoice
from app.rules.core import rule_v16
from app.rules.registry import RuleContext
from app.storage import LocalStorage
from app.vendor_memory import fetch_vendor_memory, find_vendor_tax_ids_in_ocr

pytestmark = pytest.mark.integration

AUTH_SECRET = "m91-auth-secret"


def test_v16_checks_vendor_master_name_aliases_and_tax_id():
    inv = Invoice(
        supplier_name="Shwapno Super Shop Ltd",
        supplier_tax_id="001234567-0101",
        invoice_number="INV-1",
        invoice_date=date(2026, 12, 12),
        currency="BDT",
        grand_total="100.00",
    )
    # Matching canonical or alias passes
    ctx_ok = RuleContext(
        jurisdiction="BD-VAT",
        vendor_master_tax_id="0012345670101",
        vendor_master_name="ACI Logistics Ltd",
        vendor_master_aliases=frozenset({"Shwapno Super Shop Ltd"}),
    )
    assert rule_v16(inv, ctx_ok) == []

    # Mismatched name raises soft V16
    ctx_bad_name = RuleContext(
        jurisdiction="BD-VAT",
        vendor_master_tax_id="0012345670101",
        vendor_master_name="Other Vendor Ltd",
    )
    issues = rule_v16(inv, ctx_bad_name)
    assert len(issues) == 1
    assert issues[0].rule_id == "V16"
    assert issues[0].severity == "soft"
    assert issues[0].fields == ("supplier_name",)


def test_find_vendor_tax_ids_drops_tenant_own_id():
    ocr = "Buyer BIN: 999888777-0001\nSupplier BIN: 001234567-0101\nGSTIN: 27AAAPS1234C1Z8"
    ids = find_vendor_tax_ids_in_ocr(ocr, tenant_tax_id="9998887770001")
    assert ids == ["27AAAPS1234C1Z8", "0012345670101"]


def test_vendor_memory_only_learns_from_approved_corrections_and_isolates_tenants(dsn, tmp_path):
    async def run() -> None:
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        t_b = str(await add_tenant(a))
        doc_rej = str(await add_document(a, t_a))
        doc_app = str(await add_document(a, t_a))

        base_data = {
            "document_kind": "tax_invoice",
            "supplier_name": "Acme BD Ltd",
            "supplier_tax_id": "0012345670101",
            "buyer_name": "Buyer",
            "buyer_tax_id": None,
            "invoice_number": "INV-M9",
            "invoice_date": "2026-12-12",
            "due_date": None,
            "currency": "BDT",
            "subtotal": "100.00",
            "round_off": "0.00",
            "grand_total": "115.00",
            "tax_lines": [{"label": "VAT", "rate": "15", "amount": "15.00"}],
            "line_items": [],
            "bank_account": None,
            "exchange_rate": None,
        }

        async def seed_task(doc_id: str) -> str:
            ext_id = str(uuid.uuid4())
            task_id = str(uuid.uuid4())
            await a.execute(
                """INSERT INTO extractions
                   (id, tenant_id, document_id, run_no, stage, revision,
                    schema_version, prompt_version, model, data, signals, issues)
                   VALUES (%s, %s, %s, 1, 'model', 0, 'inv-1.0', 'invoice-v1', 'fake',
                           %s::jsonb, '{"fields":{}}'::jsonb, '[]'::jsonb)""",
                (ext_id, t_a, doc_id, json.dumps(base_data)),
            )
            await a.execute(
                """INSERT INTO review_tasks
                   (id, tenant_id, document_id, run_no, round, level, extraction_id, status)
                   VALUES (%s, %s, %s, 1, 1, 1, %s, 'open')""",
                (task_id, t_a, doc_id, ext_id),
            )
            return task_id

        task_rej = await seed_task(doc_rej)
        task_app = await seed_task(doc_app)
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            app = create_app(
                Settings(database_url=dsn, storage_root=str(tmp_path), auth_secret=AUTH_SECRET),
                pool=pool,
                storage=LocalStorage(tmp_path),
            )
            tok_a = sign_token(
                tenant_id=t_a, user_id=str(uuid.uuid4()), role="reviewer", secret=AUTH_SECRET
            )
            headers_a = {"Authorization": f"Bearer {tok_a}"}

            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as client:
                    # 1. Rejected decision must NOT write vendor memory
                    r1 = await client.post(
                        f"/review-tasks/{task_rej}/decision",
                        json={
                            "version": 1,
                            "decision": "reject",
                            "corrections": [
                                {
                                    "field_path": "invoice_number",
                                    "new_value": "INV-REJECTED",
                                    "reason_code": "ocr_misread",
                                }
                            ],
                        },
                        headers=headers_a,
                    )
                    assert r1.status_code == 200

                    a = await admin(dsn)
                    assert (
                        await scalar(
                            a, "SELECT count(*) FROM vendor_profiles WHERE tenant_id = %s", (t_a,)
                        )
                        == 0
                    )
                    await a.close()

                    # 2. Approved decision with corrections writes vendor_profiles + vendor_aliases
                    r2 = await client.post(
                        f"/review-tasks/{task_app}/decision",
                        json={
                            "version": 1,
                            "decision": "approve",
                            "corrections": [
                                {
                                    "field_path": "invoice_date",
                                    "new_value": "2026-12-10",
                                    "reason_code": "ocr_misread",
                                }
                            ],
                        },
                        headers=headers_a,
                    )
                    assert r2.status_code == 200

            # Tenant A fetches memory by OCR tax ID; Tenant B sees nothing (RLS)
            async with tenant_tx(pool, t_a) as conn_a:
                mem_a = await fetch_vendor_memory(
                    conn_a,
                    ocr_text="MUSHAK 6.3\nBIN: 001234567-0101\nAcme BD Ltd",
                    schema_version="inv-1.0",
                )
            async with tenant_tx(pool, t_b) as conn_b:
                mem_b = await fetch_vendor_memory(
                    conn_b,
                    ocr_text="MUSHAK 6.3\nBIN: 001234567-0101\nAcme BD Ltd",
                    schema_version="inv-1.0",
                )
            assert mem_a is not None
            assert mem_a["canonical_name"] == "Acme BD Ltd"
            assert "Acme BD Ltd" in mem_a["aliases"]
            assert len(mem_a["corrections"]) == 1
            assert mem_a["corrections"][0]["correct_value"] == "2026-12-10"
            assert mem_b is None
        finally:
            await pool.close()

        a = await admin(dsn)
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM audit_log WHERE tenant_id = %s AND action = 'memory.written'",
                (t_a,),
            )
            == 1
        )
        await a.close()

    run_async(run())
