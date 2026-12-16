"""Integration tests for upload batches, GET /batches/{id}, POST /review/bulk-decision, and batch exports."""

import csv
import hashlib
import io
import json
import uuid
import zipfile

import httpx
import pytest
from helpers import add_tenant, admin, run_async
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from app.api.auth import sign_token
from app.api.main import create_app
from app.core.config import Settings
from app.jobs.publisher import build_sinks, publish_one
from app.storage import LocalStorage

pytestmark = pytest.mark.integration

AUTH_SECRET = "batch-review-test-secret-32chars!"


def _auth(tenant_id: str, user_id: str | None = None, role: str = "reviewer") -> dict[str, str]:
    tok = sign_token(
        tenant_id=tenant_id,
        user_id=user_id or str(uuid.uuid4()),
        role=role,
        secret=AUTH_SECRET,
    )
    return {"Authorization": f"Bearer {tok}"}


def _invoice_data(inv_no: str, total: str = "1150.00") -> dict:
    return {
        "invoice_number": inv_no,
        "invoice_date": "2026-12-01",
        "supplier_name": "Dhaka Supplies Ltd",
        "supplier_tax_id": "1234567890101",
        "buyer_name": "Buyer Ltd",
        "currency": "BDT",
        "subtotal": "1000.00",
        "tax_lines": [{"label": "VAT", "rate": "15", "amount": "150.00"}],
        "grand_total": total,
    }


async def _seed_batch_doc(
    conn,
    *,
    tenant_id: str,
    batch_id: str,
    filename: str,
    status: str = "NEEDS_REVIEW",
    doc_type: str | None = "invoice",
    data: dict | None = None,
    signals: dict | None = None,
    issues: list | None = None,
    task_status: str = "open",
    task_decision: str | None = None,
    assigned_to: str | None = None,
    failure_reason: str | None = None,
) -> tuple[str, str | None]:
    doc_id = str(uuid.uuid4())
    sha = hashlib.sha256(f"{batch_id}:{filename}:{doc_id}".encode()).digest()
    await conn.execute(
        """INSERT INTO documents
           (id, tenant_id, sha256, file_key, source, status, doc_type, currency,
            upload_batch_id, filename, failure_reason)
           VALUES (%s, %s, %s, %s, 'upload', %s, %s, 'BDT', %s, %s, %s)""",
        (
            doc_id,
            tenant_id,
            sha,
            f"{tenant_id}/{doc_id}/{filename}",
            status,
            doc_type,
            batch_id,
            filename,
            failure_reason,
        ),
    )
    if data is not None:
        await conn.execute(
            """INSERT INTO extractions
               (id, tenant_id, document_id, run_no, stage, revision,
                schema_version, prompt_version, model, data, signals, issues)
               VALUES (%s, %s, %s, 1, 'model', 1, 'inv-1.0', 'invoice_v1', 'gpt-5.4-mini',
                       %s::jsonb, %s::jsonb, %s::jsonb)""",
            (
                uuid.uuid4(),
                tenant_id,
                doc_id,
                json.dumps(data),
                json.dumps(signals or {"fields": {"grand_total": {"confidence": 0.96}}}),
                json.dumps(issues or []),
            ),
        )
    task_id: str | None = None
    if status == "NEEDS_REVIEW":
        task_id = str(uuid.uuid4())
        await conn.execute(
            """INSERT INTO review_tasks
               (id, tenant_id, document_id, run_no, round, level, status, decision, assigned_to)
               VALUES (%s, %s, %s, 1, 1, 1, %s, %s, %s)""",
            (task_id, tenant_id, doc_id, task_status, task_decision, assigned_to),
        )
    return doc_id, task_id


def test_batch_cross_tenant_returns_404_and_needs_attention_sorts_first(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        t_b = str(await add_tenant(a))
        batch_id = str(uuid.uuid4())
        await _seed_batch_doc(
            a, tenant_id=t_a, batch_id=batch_id, filename="clean.pdf", data=_invoice_data("INV-CLEAN")
        )
        await _seed_batch_doc(
            a,
            tenant_id=t_a,
            batch_id=batch_id,
            filename="hard.pdf",
            data=_invoice_data("INV-HARD"),
            issues=[{"rule_id": "V09", "severity": "hard", "fields": ["grand_total"], "message": "Bad"}],
        )
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            cfg = Settings(database_url=dsn, storage_root=str(tmp_path), auth_secret=AUTH_SECRET)
            app = create_app(cfg, pool=pool, storage=LocalStorage(tmp_path))
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    assert (await client.get(f"/batches/{batch_id}", headers=_auth(t_b))).status_code == 404
                    r_a = await client.get(f"/batches/{batch_id}", headers=_auth(t_a))
                    assert r_a.status_code == 200
                    body = r_a.json()
                    assert body["counts"]["all"] == 2
                    assert body["counts"]["clean"] == 1
                    assert body["counts"]["needs_attention"] == 1
                    assert body["items"][0]["is_clean"] is False
        finally:
            await pool.close()

    run_async(run())


def test_batch_max_files_enforced_by_backend(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            cfg = Settings(
                database_url=dsn,
                storage_root=str(tmp_path),
                auth_secret=AUTH_SECRET,
                max_files_per_batch=2,
            )
            app = create_app(cfg, pool=pool, storage=LocalStorage(tmp_path))
            headers = _auth(t_a, role="reviewer")
            limit_batch = str(uuid.uuid4())
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    for idx in range(2):
                        b_bytes = f"file-{idx}".encode()
                        r = await client.post(
                            "/documents",
                            headers=headers,
                            json={
                                "sha256": hashlib.sha256(b_bytes).hexdigest(),
                                "size_bytes": len(b_bytes),
                                "filename": f"f{idx}.pdf",
                                "upload_batch_id": limit_batch,
                            },
                        )
                        assert r.status_code == 201
                    b_over = b"file-over"
                    r_over = await client.post(
                        "/documents",
                        headers=headers,
                        json={
                            "sha256": hashlib.sha256(b_over).hexdigest(),
                            "size_bytes": len(b_over),
                            "filename": "over.pdf",
                            "upload_batch_id": limit_batch,
                        },
                    )
                    assert r_over.status_code == 422
        finally:
            await pool.close()

    run_async(run())


def test_bulk_decision_refused_when_disabled_and_per_item_refusals_and_audit(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        batch_id = str(uuid.uuid4())
        reviewer_id = str(uuid.uuid4())
        other_reviewer_id = str(uuid.uuid4())

        _, task_clean = await _seed_batch_doc(
            a, tenant_id=t_a, batch_id=batch_id, filename="clean.pdf", data=_invoice_data("INV-CLEAN-1")
        )
        _, task_hard = await _seed_batch_doc(
            a,
            tenant_id=t_a,
            batch_id=batch_id,
            filename="hard.pdf",
            data=_invoice_data("INV-HARD-1"),
            issues=[{"rule_id": "V09", "severity": "hard", "fields": ["grand_total"], "message": "Mismatch"}],
        )
        _, task_dup = await _seed_batch_doc(
            a,
            tenant_id=t_a,
            batch_id=batch_id,
            filename="dup.pdf",
            data=_invoice_data("INV-DUP-1"),
            issues=[
                {"rule_id": "V14", "severity": "hard", "fields": ["invoice_number"], "message": "Duplicate"}
            ],
        )
        _, task_noninv = await _seed_batch_doc(
            a, tenant_id=t_a, batch_id=batch_id, filename="noninv.pdf", doc_type="non_invoice", data=None
        )
        _, task_lowconf = await _seed_batch_doc(
            a,
            tenant_id=t_a,
            batch_id=batch_id,
            filename="lowconf.pdf",
            data=_invoice_data("INV-LOW-1"),
            signals={"fields": {"grand_total": {"confidence": 0.62}}},
        )
        _, task_missing_conf = await _seed_batch_doc(
            a,
            tenant_id=t_a,
            batch_id=batch_id,
            filename="missingconf.pdf",
            data=_invoice_data("INV-MISSCONF-1"),
            signals={"fields": {"grand_total": {"confidence": None}}},
        )
        _, task_claimed = await _seed_batch_doc(
            a,
            tenant_id=t_a,
            batch_id=batch_id,
            filename="claimed.pdf",
            data=_invoice_data("INV-CLAIM-1"),
            task_status="claimed",
            assigned_to=other_reviewer_id,
        )
        doc_not_nr, _ = await _seed_batch_doc(
            a,
            tenant_id=t_a,
            batch_id=batch_id,
            filename="processing.pdf",
            status="PROCESSING",
            data=_invoice_data("INV-PROC-1"),
        )
        task_not_nr = str(uuid.uuid4())
        await a.execute(
            """INSERT INTO review_tasks (id, tenant_id, document_id, run_no, round, level, status)
               VALUES (%s, %s, %s, 1, 1, 1, 'open')""",
            (task_not_nr, t_a, doc_not_nr),
        )
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        storage = LocalStorage(tmp_path)
        headers_a = _auth(t_a, user_id=reviewer_id, role="reviewer")
        try:
            cfg_off = Settings(
                database_url=dsn,
                storage_root=str(tmp_path),
                auth_secret=AUTH_SECRET,
                bulk_approve_enabled=False,
            )
            app_off = create_app(cfg_off, pool=pool, storage=storage)
            async with app_off.router.lifespan_context(app_off):
                transport = httpx.ASGITransport(app=app_off)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    r_refused = await client.post(
                        "/review/bulk-decision",
                        headers=headers_a,
                        json={"task_ids": [task_clean], "decision": "approve"},
                    )
                    assert r_refused.status_code == 403

            cfg_on = Settings(
                database_url=dsn,
                storage_root=str(tmp_path),
                auth_secret=AUTH_SECRET,
                bulk_approve_enabled=True,
            )
            app_on = create_app(cfg_on, pool=pool, storage=storage)
            async with app_on.router.lifespan_context(app_on):
                transport = httpx.ASGITransport(app=app_on)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    r_bulk = await client.post(
                        "/review/bulk-decision",
                        headers=headers_a,
                        json={
                            "task_ids": [
                                task_clean,
                                task_hard,
                                task_dup,
                                task_noninv,
                                task_lowconf,
                                task_missing_conf,
                                task_claimed,
                                task_not_nr,
                            ],
                            "decision": "approve",
                        },
                    )
                    assert r_bulk.status_code == 200
                    res_json = r_bulk.json()
                    assert res_json["succeeded"] == 1
                    assert res_json["failed"] == 7
                    by_tid = {item["task_id"]: item for item in res_json["results"]}
                    assert by_tid[task_clean]["ok"] is True
                    for bad_tid in (
                        task_hard,
                        task_dup,
                        task_noninv,
                        task_lowconf,
                        task_missing_conf,
                        task_claimed,
                        task_not_nr,
                    ):
                        assert by_tid[bad_tid]["ok"] is False

                    assert (
                        await client.post(
                            "/review/bulk-decision",
                            headers=headers_a,
                            json={"task_ids": [task_noninv], "decision": "reject"},
                        )
                    ).status_code == 422

                    r_rej = await client.post(
                        "/review/bulk-decision",
                        headers=headers_a,
                        json={
                            "task_ids": [task_noninv],
                            "decision": "reject",
                            "reason_code": "not_an_invoice",
                        },
                    )
                    assert r_rej.status_code == 200
                    assert r_rej.json()["succeeded"] == 1

            a2 = await admin(dsn)
            audit_rows = await (
                await a2.execute(
                    """SELECT document_id, action, payload
                       FROM audit_log
                       WHERE action IN ('document.approved', 'document.rejected')"""
                )
            ).fetchall()
            assert len(audit_rows) == 2
            for row in audit_rows:
                assert row[2]["bulk"] is True
                assert "grand_total" not in row[2]
            await a2.close()
        finally:
            await pool.close()

    run_async(run())


def test_batch_export_contains_only_approved_docs_from_that_batch(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        batch_id = str(uuid.uuid4())
        other_batch = str(uuid.uuid4())
        await _seed_batch_doc(
            a,
            tenant_id=t_a,
            batch_id=batch_id,
            filename="b1.pdf",
            status="APPROVED",
            data=_invoice_data("INV-B1-1"),
        )
        await _seed_batch_doc(
            a,
            tenant_id=t_a,
            batch_id=other_batch,
            filename="b2.pdf",
            status="APPROVED",
            data=_invoice_data("INV-OTHER-BATCH"),
        )
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            cfg = Settings(database_url=dsn, storage_root=str(tmp_path), auth_secret=AUTH_SECRET)
            app = create_app(cfg, pool=pool, storage=LocalStorage(tmp_path))
            headers = _auth(t_a, role="reviewer")
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    csv_res = await client.get(f"/exports/csv?batch_id={batch_id}", headers=headers)
                    assert csv_res.status_code == 200
                    rows = list(csv.reader(io.StringIO(csv_res.text)))
                    assert len(rows) == 2
                    assert rows[1][1] == "INV-B1-1"
                    assert "INV-OTHER-BATCH" not in csv_res.text

                    xlsx_res = await client.get(f"/exports/xlsx?batch_id={batch_id}", headers=headers)
                    assert xlsx_res.status_code == 200
                    with zipfile.ZipFile(io.BytesIO(xlsx_res.content), "r") as zf:
                        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
                    assert "INV-B1-1" in sheet_xml
                    assert "INV-OTHER-BATCH" not in sheet_xml
        finally:
            await pool.close()

    run_async(run())


def test_row_approve_sets_finalizing_count_and_exports_only_after_finalize(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        batch_id = str(uuid.uuid4())
        doc_id, task_clean = await _seed_batch_doc(
            a, tenant_id=t_a, batch_id=batch_id, filename="row-clean.pdf", data=_invoice_data("INV-ROW-1")
        )
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            cfg = Settings(
                database_url=dsn,
                storage_root=str(tmp_path),
                auth_secret=AUTH_SECRET,
                bulk_approve_enabled=False,
            )
            app = create_app(cfg, pool=pool, storage=LocalStorage(tmp_path))
            headers = _auth(t_a, role="reviewer")
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    r_dec = await client.post(
                        f"/review-tasks/{task_clean}/decision",
                        headers=headers,
                        json={"decision": "approve", "version": 1},
                    )
                    assert r_dec.status_code == 200

                    r_batch_pre = await client.get(f"/batches/{batch_id}", headers=headers)
                    assert r_batch_pre.status_code == 200
                    assert r_batch_pre.json()["finalizing_count"] == 1

                    # Export before finalize must NOT include the unfinalized document
                    r_csv_pre = await client.get(f"/exports/csv?batch_id={batch_id}", headers=headers)
                    assert r_csv_pre.status_code == 200
                    assert "INV-ROW-1" not in r_csv_pre.text

                    # Simulate worker finalize completing
                    a2 = await admin(dsn)
                    await a2.execute("UPDATE documents SET status = 'APPROVED' WHERE id = %s", (doc_id,))
                    await a2.close()

                    r_batch_post = await client.get(f"/batches/{batch_id}", headers=headers)
                    assert r_batch_post.json()["finalizing_count"] == 0

                    r_csv_post = await client.get(f"/exports/csv?batch_id={batch_id}", headers=headers)
                    assert r_csv_post.status_code == 200
                    assert "INV-ROW-1" in r_csv_post.text
        finally:
            await pool.close()

    run_async(run())


def test_failed_finalize_appears_in_dead_letter_and_is_not_exportable(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        batch_id = str(uuid.uuid4())
        doc_id, _ = await _seed_batch_doc(
            a,
            tenant_id=t_a,
            batch_id=batch_id,
            filename="fin-fail.pdf",
            status="NEEDS_REVIEW",
            data=_invoice_data("INV-FINFAIL-1"),
            task_status="resolved",
            task_decision="approve",
        )
        await a.execute(
            """INSERT INTO jobs (tenant_id, document_id, run_no, kind, status, attempts, max_attempts,
                                 last_error, dedup_key)
               VALUES (%s, %s, 1, 'resume', 'dead', 3, 3, 'FinalizeBoom', %s)""",
            (t_a, doc_id, f"resume-dead:{doc_id}"),
        )
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            cfg = Settings(database_url=dsn, storage_root=str(tmp_path), auth_secret=AUTH_SECRET)
            app = create_app(cfg, pool=pool, storage=LocalStorage(tmp_path))
            headers = _auth(t_a, role="admin")
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    dlq = (await client.get("/admin/dead-letter", headers=headers)).json()
                    assert len(dlq) == 1
                    assert dlq[0]["document_id"] == doc_id
                    assert dlq[0]["kind"] == "resume"

                    # Not exportable while finalize failed
                    r_csv = await client.get(f"/exports/csv?batch_id={batch_id}", headers=headers)
                    assert "INV-FINFAIL-1" not in r_csv.text

                    # Failed finalize is not counted as finalizing, and increments finalize_failed_count
                    r_batch = await client.get(f"/batches/{batch_id}", headers=headers)
                    assert r_batch.json()["finalizing_count"] == 0
                    assert r_batch.json()["finalize_failed_count"] == 1

                    # Retry re-queues resume job keeping NEEDS_REVIEW
                    r_retry = await client.post(f"/admin/documents/{doc_id}/retry", headers=headers)
                    assert r_retry.status_code == 200
                    assert r_retry.json()["status"] == "NEEDS_REVIEW"
        finally:
            await pool.close()

    run_async(run())


def test_filename_sanitized_capped_and_excluded_from_audit(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            cfg = Settings(database_url=dsn, storage_root=str(tmp_path), auth_secret=AUTH_SECRET)
            app = create_app(cfg, pool=pool, storage=LocalStorage(tmp_path))
            headers = _auth(t_a, role="reviewer")
            long_name = "C:\\secret\\dir\\" + ("x" * 200) + ".pdf"
            payload_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    r = await client.post(
                        "/documents",
                        headers=headers,
                        json={
                            "sha256": hashlib.sha256(payload_bytes).hexdigest(),
                            "size_bytes": len(payload_bytes),
                            "filename": long_name,
                        },
                    )
                    assert r.status_code == 201
                    doc_id = r.json()["document_id"]
            a2 = await admin(dsn)
            row = await (
                await a2.execute("SELECT filename FROM documents WHERE id = %s", (doc_id,))
            ).fetchone()
            assert row is not None
            stored = row[0]
            assert "\\" not in stored and "/" not in stored and "secret" not in stored
            assert stored.endswith(".pdf")
            assert len(stored) <= 128
            audit_rows = await (
                await a2.execute("SELECT payload::text FROM audit_log WHERE document_id = %s", (doc_id,))
            ).fetchall()
            for ar in audit_rows:
                assert stored not in ar[0]
                assert "secret" not in ar[0]
            await a2.close()
        finally:
            await pool.close()

    run_async(run())


def test_empty_database_seeds_default_tenant(dsn, tmp_path):
    async def run():
        conn = await AsyncConnection.connect(dsn, autocommit=True)
        try:
            count_before = (await (await conn.execute("SELECT COUNT(*) FROM tenants")).fetchone())[0]
            assert count_before == 0
        finally:
            await conn.close()

        seeded_tenant = str(uuid.uuid4())
        cfg = Settings(
            database_url=dsn,
            storage_root=str(tmp_path),
            auth_secret=AUTH_SECRET,
            auth_tenant_id=seeded_tenant,
        )
        app = create_app(cfg, storage=LocalStorage(tmp_path))
        async with app.router.lifespan_context(app):
            pass

        conn2 = await AsyncConnection.connect(dsn, autocommit=True)
        try:
            row = await (
                await conn2.execute("SELECT name FROM tenants WHERE id = %s", (seeded_tenant,))
            ).fetchone()
            assert row is not None and row[0] == "default"
        finally:
            await conn2.close()

    run_async(run())


def test_demo_publisher_noop_sink_uses_skipped_demo_status(dsn):
    async def run():
        a = await admin(dsn)
        t_id = str(await add_tenant(a))
        doc_id, _ = await _seed_batch_doc(
            a,
            tenant_id=t_id,
            batch_id=str(uuid.uuid4()),
            filename="demo.pdf",
            status="APPROVED",
            data=_invoice_data("INV-DEMO-1"),
        )
        ext_row = await (
            await a.execute("SELECT id FROM extractions WHERE document_id = %s", (doc_id,))
        ).fetchone()
        assert ext_row is not None
        outbox_id = str(uuid.uuid4())
        idem_key = f"{t_id}:{doc_id}:tally"
        await a.execute(
            """INSERT INTO outbox
               (id, tenant_id, document_id, extraction_id, sink, idempotency_key, payload, status)
               VALUES (%s, %s, %s, %s, 'tally', %s, %s::jsonb, 'pending')""",
            (outbox_id, t_id, doc_id, str(ext_row[0]), idem_key, json.dumps({"document_id": doc_id})),
        )
        await a.execute("SET ROLE docint_publisher")
        sinks = build_sinks(Settings(environment="demo", tally_url="", database_url=dsn))
        did_work = await publish_one(a, sinks)
        assert did_work is True
        await a.execute("RESET ROLE")
        o_row = await (
            await a.execute("SELECT status, last_error FROM outbox WHERE id = %s", (outbox_id,))
        ).fetchone()
        d_row = await (
            await a.execute("SELECT sync_status FROM documents WHERE id = %s", (doc_id,))
        ).fetchone()
        assert o_row == ("skipped_demo", None)
        assert d_row == ("DEMO_SKIPPED",)
        audit_row = await (
            await a.execute(
                """SELECT action, payload FROM audit_log
                   WHERE document_id = %s AND action = 'outbox.skipped_demo'""",
                (doc_id,),
            )
        ).fetchone()
        assert audit_row is not None and audit_row[0] == "outbox.skipped_demo"
        await a.close()

    run_async(run())


def test_non_demo_empty_tally_url_fails_never_sent(dsn):
    async def run():
        a = await admin(dsn)
        t_id = str(await add_tenant(a))
        doc_id, _ = await _seed_batch_doc(
            a,
            tenant_id=t_id,
            batch_id=str(uuid.uuid4()),
            filename="prod.pdf",
            status="APPROVED",
            data=_invoice_data("INV-PROD-1"),
        )
        ext_row = await (
            await a.execute("SELECT id FROM extractions WHERE document_id = %s", (doc_id,))
        ).fetchone()
        assert ext_row is not None
        outbox_id = str(uuid.uuid4())
        idem_key = f"{t_id}:{doc_id}:tally"
        await a.execute(
            """INSERT INTO outbox
               (id, tenant_id, document_id, extraction_id, sink, idempotency_key, payload, status)
               VALUES (%s, %s, %s, %s, 'tally', %s, %s::jsonb, 'pending')""",
            (outbox_id, t_id, doc_id, str(ext_row[0]), idem_key, json.dumps({"document_id": doc_id})),
        )
        await a.execute("SET ROLE docint_publisher")
        sinks = build_sinks(
            Settings(environment="production", llm_provider="openai", tally_url="", database_url=dsn)
        )
        did_work = await publish_one(a, sinks)
        assert did_work is True
        await a.execute("RESET ROLE")
        o_row = await (
            await a.execute("SELECT status, last_error FROM outbox WHERE id = %s", (outbox_id,))
        ).fetchone()
        d_row = await (
            await a.execute("SELECT sync_status FROM documents WHERE id = %s", (doc_id,))
        ).fetchone()
        assert o_row == ("failed", "TallySinkError")
        assert d_row[0] != "SYNCED"
        await a.close()

    run_async(run())


def test_batch_id_invalid_uuid_returns_422(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            cfg = Settings(database_url=dsn, storage_root=str(tmp_path), auth_secret=AUTH_SECRET)
            app = create_app(cfg, pool=pool, storage=LocalStorage(tmp_path))
            headers = _auth(t_a, role="reviewer")
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    assert (await client.get("/batches/not-a-uuid", headers=headers)).status_code == 422
                    assert (
                        await client.get("/exports/csv?batch_id=not-a-uuid", headers=headers)
                    ).status_code == 422
        finally:
            await pool.close()

    run_async(run())


def test_no_data_extracted_refuses_approve_and_returns_attention_reason(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        batch_id = str(uuid.uuid4())
        _, task_nodata = await _seed_batch_doc(
            a,
            tenant_id=t_a,
            batch_id=batch_id,
            filename="scan.pdf",
            status="NEEDS_REVIEW",
            doc_type="invoice",
            data=None,
            failure_reason="scanned document; OCR is off in demo mode",
        )
        _, _ = await _seed_batch_doc(
            a,
            tenant_id=t_a,
            batch_id=batch_id,
            filename="b03.pdf",
            data=_invoice_data("INV-B03"),
            issues=[{"rule_id": "B03", "severity": "hard", "fields": ["tax_lines"], "message": "VAT"}],
        )
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            cfg = Settings(database_url=dsn, storage_root=str(tmp_path), auth_secret=AUTH_SECRET)
            app = create_app(cfg, pool=pool, storage=LocalStorage(tmp_path))
            headers = _auth(t_a, role="reviewer")
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    r_task = await client.get(f"/review-tasks/{task_nodata}", headers=headers)
                    assert r_task.status_code == 200
                    issues = r_task.json()["issues"]
                    assert any(
                        i["severity"] == "hard" and i["message"] == "no data extracted"
                        for i in issues
                    )

                    r_app = await client.post(
                        f"/review-tasks/{task_nodata}/decision",
                        headers=headers,
                        json={"decision": "approve", "version": 1, "override_reason": "try"},
                    )
                    assert r_app.status_code == 422
                    assert "no data extracted" in r_app.json()["detail"]

                    r_batch = await client.get(f"/batches/{batch_id}", headers=headers)
                    assert r_batch.status_code == 200
                    by_name = {i["filename"]: i for i in r_batch.json()["items"]}
                    assert by_name["scan.pdf"]["attention_reason"] == "no data extracted"
                    assert by_name["b03.pdf"]["attention_reason"] == "hard flag B03"

                    # Reject remains allowed
                    r_rej = await client.post(
                        f"/review-tasks/{task_nodata}/decision",
                        headers=headers,
                        json={"decision": "reject", "version": 1},
                    )
                    assert r_rej.status_code == 200
        finally:
            await pool.close()

    run_async(run())
