"""Integration tests for GET /exports/csv: approved-only filter, formula safety, and RLS."""

import csv
import io
import json
import uuid
import zipfile
from decimal import Decimal

import httpx
import pytest
from helpers import add_document, add_tenant, admin, run_async
from psycopg_pool import AsyncConnectionPool

from app.api.auth import sign_token
from app.api.main import create_app
from app.core.config import Settings
from app.extraction.normalize import InvoiceTaxLine
from app.storage import LocalStorage

pytestmark = pytest.mark.integration

AUTH_SECRET = "export-test-secret"


def _auth(tenant_id: str, role: str = "uploader") -> dict[str, str]:
    tok = sign_token(
        tenant_id=tenant_id,
        user_id=str(uuid.uuid4()),
        role=role,
        secret=AUTH_SECRET,
    )
    return {"Authorization": f"Bearer {tok}"}


async def _seed_doc(a, t: uuid.UUID, status: str, inv_no: str, supplier_name: str = "Acme Ltd") -> None:
    d = await add_document(a, t)
    await a.execute(
        "UPDATE documents SET status = %s, doc_type = 'invoice', jurisdiction = 'BD-VAT', currency = 'BDT' "
        "WHERE id = %s",
        (status, d),
    )
    data = {
        "invoice_number": inv_no,
        "invoice_date": "2026-12-01",
        "supplier_name": supplier_name,
        "supplier_tax_id": "1234567890101",
        "buyer_name": "Buyer",
        "currency": "BDT",
        "subtotal": "1000.00",
        "tax_lines": [
            InvoiceTaxLine(
                label="VAT", rate=Decimal("15"), amount=Decimal("150.00")
            ).model_dump(mode="json")
        ],
        "grand_total": "1150.00",
    }
    await a.execute(
        """INSERT INTO extractions
           (id, tenant_id, document_id, run_no, stage, revision,
            schema_version, prompt_version, model, data, signals, issues)
           VALUES (%s, %s, %s, 1, 'reviewed', 1, 'inv-1.0', 'invoice_v1', 'gpt-5.4-mini',
                   %s::jsonb, '{}'::jsonb, '[]'::jsonb)""",
        (uuid.uuid4(), t, d, json.dumps(data)),
    )


def test_export_csv_excludes_rejected_and_unapproved_and_enforces_rls(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t_a = await add_tenant(a)
        t_b = await add_tenant(a)
        await _seed_doc(a, t_a, "APPROVED", "INV-APP-1", supplier_name="=CMD('calc')")
        await _seed_doc(a, t_a, "REJECTED", "INV-REJ-1")
        await _seed_doc(a, t_a, "NEEDS_REVIEW", "INV-REV-1")
        await _seed_doc(a, t_a, "QUARANTINED", "INV-QUA-1")
        await _seed_doc(a, t_b, "APPROVED", "INV-OTHER-TENANT")
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            app = create_app(
                Settings(database_url=dsn, storage_root=str(tmp_path), auth_secret=AUTH_SECRET),
                pool=pool,
                storage=LocalStorage(tmp_path),
            )
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    unauth = await client.get("/exports/csv")
                    assert unauth.status_code == 401

                    res = await client.get("/exports/csv", headers=_auth(str(t_a)))
                    assert res.status_code == 200
                    assert res.headers["content-type"].startswith("text/csv")
                    rows = list(csv.reader(io.StringIO(res.text)))
                    assert len(rows) == 2
                    assert rows[1][1] == "INV-APP-1"
                    assert rows[1][3] == "'=CMD('calc')"
                    assert "INV-REJ-1" not in res.text
                    assert "INV-REV-1" not in res.text
                    assert "INV-QUA-1" not in res.text
                    assert "INV-OTHER-TENANT" not in res.text

                    xlsx_res = await client.get("/exports/xlsx", headers=_auth(str(t_a)))
                    assert xlsx_res.status_code == 200
                    assert "spreadsheetml" in xlsx_res.headers["content-type"]
                    with zipfile.ZipFile(io.BytesIO(xlsx_res.content), "r") as zf:
                        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
                    assert "INV-APP-1" in sheet_xml
                    assert "'=CMD('calc')" in sheet_xml
                    assert "INV-REJ-1" not in sheet_xml
                    assert "INV-OTHER-TENANT" not in sheet_xml
        finally:
            await pool.close()

    run_async(run())


def test_export_excludes_approved_non_invoice_without_blank_row(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t_a = await add_tenant(a)
        d = await add_document(a, t_a)
        await a.execute(
            "UPDATE documents SET status = 'APPROVED', doc_type = 'non_invoice', jurisdiction = 'GENERIC' "
            "WHERE id = %s",
            (d,),
        )
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            app = create_app(
                Settings(database_url=dsn, storage_root=str(tmp_path), auth_secret=AUTH_SECRET),
                pool=pool,
                storage=LocalStorage(tmp_path),
            )
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    csv_res = await client.get("/exports/csv", headers=_auth(str(t_a)))
                    assert csv_res.status_code == 200
                    rows = list(csv.reader(io.StringIO(csv_res.text)))
                    assert len(rows) == 1  # header only, no blank row

                    xlsx_res = await client.get("/exports/xlsx", headers=_auth(str(t_a)))
                    assert xlsx_res.status_code == 200
                    with zipfile.ZipFile(io.BytesIO(xlsx_res.content), "r") as zf:
                        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
                    assert '<row r="2">' not in sheet_xml
        finally:
            await pool.close()

    run_async(run())
