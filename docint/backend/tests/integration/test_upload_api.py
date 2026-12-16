"""Integration tests for upload endpoints: dedup, SHA-256 verification, and RLS isolation."""

import hashlib
import uuid

import httpx
import pytest
from helpers import add_tenant, admin, run_async, scalar
from psycopg_pool import AsyncConnectionPool

from app.api.auth import sign_token
from app.api.main import create_app
from app.core.config import Settings
from app.storage import LocalStorage, S3Storage

pytestmark = pytest.mark.integration


TEST_AUTH_SECRET = "test-auth-secret"


def _make_settings(dsn: str, tmp_path) -> Settings:
    return Settings(database_url=dsn, storage_root=str(tmp_path), auth_secret=TEST_AUTH_SECRET)


def _auth_headers(tenant_id: str, role: str = "uploader") -> dict[str, str]:
    token = sign_token(
        tenant_id=tenant_id,
        user_id=str(uuid.uuid4()),
        role=role,
        secret=TEST_AUTH_SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


def test_upload_happy_path_and_duplicate_hash(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t = str(await add_tenant(a))
        await a.close()

        payload = b"%PDF-1.4 sample invoice bytes"
        sha = hashlib.sha256(payload).hexdigest()
        storage = LocalStorage(tmp_path)
        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            app = create_app(_make_settings(dsn, tmp_path), pool=pool, storage=storage)
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    headers = _auth_headers(t)
                    r1 = await client.post(
                        "/documents",
                        json={"sha256": sha, "size_bytes": len(payload), "filename": "inv.pdf"},
                        headers=headers,
                    )
                    assert r1.status_code == 201
                    d1 = r1.json()
                    assert d1["duplicate"] is False
                    assert d1["status"] == "AWAITING_UPLOAD"
                    assert d1["upload_url"]

                    # Duplicate hash for same tenant returns existing row and creates no second row
                    r2 = await client.post(
                        "/documents",
                        json={"sha256": sha, "size_bytes": len(payload), "filename": "inv-copy.pdf"},
                        headers=headers,
                    )
                    assert r2.status_code == 200
                    d2 = r2.json()
                    assert d2["duplicate"] is True
                    assert d2["document_id"] == d1["document_id"]
                    assert d2["upload_url"] is None

                    # Simulate client PUT to object storage, then complete
                    storage.put_bytes(d1["file_key"], payload, "application/pdf")
                    rc = await client.post(f"/documents/{d1['document_id']}/complete", headers=headers)
                    assert rc.status_code == 200
                    assert rc.json()["status"] == "QUEUED"
        finally:
            await pool.close()

        a = await admin(dsn)
        assert await scalar(a, "SELECT count(*) FROM documents WHERE tenant_id = %s", (t,)) == 1
        assert await scalar(a, "SELECT status FROM documents WHERE id = %s", (d1["document_id"],)) == "QUEUED"
        assert await scalar(a, "SELECT count(*) FROM jobs WHERE document_id = %s", (d1["document_id"],)) == 1
        assert (
            await scalar(
                a,
                "SELECT action FROM audit_log WHERE document_id = %s AND action = 'document.received'",
                (d1["document_id"],),
            )
            == "document.received"
        )
        await a.close()

    run_async(run())


def test_upload_complete_twice_enqueues_one_job_and_one_audit_row(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t = str(await add_tenant(a))
        await a.close()

        payload = b"%PDF-1.4 double-complete invoice bytes"
        sha = hashlib.sha256(payload).hexdigest()
        storage = LocalStorage(tmp_path)
        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            app = create_app(_make_settings(dsn, tmp_path), pool=pool, storage=storage)
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    headers = _auth_headers(t)
                    reg = await client.post(
                        "/documents",
                        json={"sha256": sha, "size_bytes": len(payload), "filename": "dup.pdf"},
                        headers=headers,
                    )
                    assert reg.status_code == 201
                    doc = reg.json()
                    storage.put_bytes(doc["file_key"], payload, "application/pdf")

                    c1 = await client.post(f"/documents/{doc['document_id']}/complete", headers=headers)
                    c2 = await client.post(f"/documents/{doc['document_id']}/complete", headers=headers)
                    assert c1.status_code == 200 and c1.json()["status"] == "QUEUED"
                    assert c2.status_code == 200 and c2.json()["status"] == "QUEUED"
        finally:
            await pool.close()

        a = await admin(dsn)
        assert await scalar(a, "SELECT count(*) FROM jobs WHERE document_id = %s", (doc["document_id"],)) == 1
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM audit_log WHERE document_id = %s AND action = 'document.received'",
                (doc["document_id"],),
            )
            == 1
        )
        await a.close()

    run_async(run())


def test_upload_sha256_mismatch_quarantines_and_enqueues_nothing(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t = str(await add_tenant(a))
        await a.close()

        claimed = hashlib.sha256(b"expected-bytes").hexdigest()
        storage = LocalStorage(tmp_path)
        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            app = create_app(_make_settings(dsn, tmp_path), pool=pool, storage=storage)
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    headers = _auth_headers(t)
                    r1 = await client.post(
                        "/documents",
                        json={"sha256": claimed, "size_bytes": 14, "filename": "bad.pdf"},
                        headers=headers,
                    )
                    assert r1.status_code == 201
                    d1 = r1.json()

                    storage.put_bytes(d1["file_key"], b"tampered-bytes")
                    rc = await client.post(f"/documents/{d1['document_id']}/complete", headers=headers)
                    assert rc.status_code == 422
                    assert rc.json()["detail"] == "sha256_mismatch"
        finally:
            await pool.close()

        a = await admin(dsn)
        assert (
            await scalar(a, "SELECT status FROM documents WHERE id = %s", (d1["document_id"],))
            == "QUARANTINED"
        )
        assert (
            await scalar(a, "SELECT failure_reason FROM documents WHERE id = %s", (d1["document_id"],))
            == "sha256_mismatch"
        )
        assert await scalar(a, "SELECT count(*) FROM jobs WHERE document_id = %s", (d1["document_id"],)) == 0
        assert (
            await scalar(
                a,
                "SELECT action FROM audit_log WHERE document_id = %s AND action = 'document.quarantined'",
                (d1["document_id"],),
            )
            == "document.quarantined"
        )
        await a.close()

    run_async(run())


def test_upload_cross_tenant_isolation(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        t_b = str(await add_tenant(a))
        await a.close()

        payload = b"shared-invoice-bytes"
        sha = hashlib.sha256(payload).hexdigest()
        storage = LocalStorage(tmp_path)
        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            app = create_app(_make_settings(dsn, tmp_path), pool=pool, storage=storage)
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    r_a = await client.post(
                        "/documents",
                        json={"sha256": sha, "size_bytes": len(payload), "filename": "a.pdf"},
                        headers=_auth_headers(t_a),
                    )
                    assert r_a.status_code == 201
                    doc_a = r_a.json()
                    storage.put_bytes(doc_a["file_key"], payload)

                    # Tenant B cannot complete Tenant A's document
                    r_cross = await client.post(
                        f"/documents/{doc_a['document_id']}/complete",
                        headers=_auth_headers(t_b),
                    )
                    assert r_cross.status_code == 404

                    # Same hash in Tenant B is treated as a separate document, not A's duplicate
                    r_b = await client.post(
                        "/documents",
                        json={"sha256": sha, "size_bytes": len(payload), "filename": "b.pdf"},
                        headers=_auth_headers(t_b),
                    )
                    assert r_b.status_code == 201
                    assert r_b.json()["document_id"] != doc_a["document_id"]
        finally:
            await pool.close()

        a = await admin(dsn)
        assert (
            await scalar(a, "SELECT status FROM documents WHERE id = %s", (doc_a["document_id"],))
            == "AWAITING_UPLOAD"
        )
        assert (
            await scalar(a, "SELECT count(*) FROM jobs WHERE document_id = %s", (doc_a["document_id"],))
            == 0
        )
        await a.close()

    run_async(run())


def test_upload_live_seaweedfs(dsn):
    storage = S3Storage(
        endpoint_url="http://127.0.0.1:8333",
        public_endpoint_url="http://localhost:8333",
        bucket="docint",
        access_key="docintadmin",
        secret_key="docintadmin",
        region="us-east-1",
    )
    # Safe to run twice against real SeaweedFS
    storage.ensure_bucket()
    storage.ensure_bucket()

    async def run():
        a = await admin(dsn)
        t = str(await add_tenant(a))
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            app = create_app(
                Settings(database_url=dsn, auth_secret=TEST_AUTH_SECRET),
                pool=pool,
                storage=storage,
            )
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with (
                    httpx.AsyncClient(transport=transport, base_url="http://test") as client,
                    httpx.AsyncClient() as http,
                ):
                    headers = _auth_headers(t)

                    # 1. Matching hash via presigned PUT
                    ok_bytes = b"%PDF-1.4 live seaweedfs test bytes"
                    ok_sha = hashlib.sha256(ok_bytes).hexdigest()
                    r1 = await client.post(
                        "/documents",
                        json={
                            "sha256": ok_sha,
                            "size_bytes": len(ok_bytes),
                            "filename": "live.pdf",
                            "content_type": "application/pdf",
                        },
                        headers=headers,
                    )
                    assert r1.status_code == 201
                    d1 = r1.json()
                    put1 = await http.put(
                        d1["upload_url"],
                        content=ok_bytes,
                        headers={"Content-Type": "application/pdf"},
                    )
                    assert put1.status_code in (200, 201, 204)
                    c1 = await client.post(f"/documents/{d1['document_id']}/complete", headers=headers)
                    assert c1.status_code == 200
                    assert c1.json()["status"] == "QUEUED"

                    # 2. Mismatched hash (same length) via presigned PUT
                    bad_claimed = hashlib.sha256(b"expected-seaweedfs").hexdigest()
                    r2 = await client.post(
                        "/documents",
                        json={
                            "sha256": bad_claimed,
                            "size_bytes": 18,
                            "filename": "bad-live.pdf",
                            "content_type": "application/pdf",
                        },
                        headers=headers,
                    )
                    assert r2.status_code == 201
                    d2 = r2.json()
                    put2 = await http.put(
                        d2["upload_url"],
                        content=b"mismatched-bytes18",
                        headers={"Content-Type": "application/pdf"},
                    )
                    assert put2.status_code in (200, 201, 204)
                    c2 = await client.post(f"/documents/{d2['document_id']}/complete", headers=headers)
                    assert c2.status_code == 422
                    assert c2.json()["detail"] == "sha256_mismatch"

                    # 3. Oversized PUT is rejected by SeaweedFS before persisting bytes
                    claimed_small = b"0123456789"
                    r3 = await client.post(
                        "/documents",
                        json={
                            "sha256": hashlib.sha256(claimed_small).hexdigest(),
                            "size_bytes": len(claimed_small),
                            "filename": "oversize-live.pdf",
                            "content_type": "application/pdf",
                        },
                        headers=headers,
                    )
                    assert r3.status_code == 201
                    d3 = r3.json()
                    put3 = await http.put(
                        d3["upload_url"],
                        content=b"x" * 2048,
                        headers={"Content-Type": "application/pdf"},
                    )
                    assert put3.status_code in (400, 403, 413)
                    assert not storage.exists(d3["file_key"])
                    c3 = await client.post(f"/documents/{d3['document_id']}/complete", headers=headers)
                    assert c3.status_code == 400
                    assert c3.json()["detail"] == "Uploaded object not found"
        finally:
            await pool.close()

        a = await admin(dsn)
        assert await scalar(a, "SELECT status FROM documents WHERE id = %s", (d1["document_id"],)) == "QUEUED"
        assert await scalar(a, "SELECT count(*) FROM jobs WHERE document_id = %s", (d1["document_id"],)) == 1
        assert (
            await scalar(a, "SELECT status FROM documents WHERE id = %s", (d2["document_id"],))
            == "QUARANTINED"
        )
        assert await scalar(a, "SELECT count(*) FROM jobs WHERE document_id = %s", (d2["document_id"],)) == 0
        assert (
            await scalar(a, "SELECT status FROM documents WHERE id = %s", (d3["document_id"],))
            == "AWAITING_UPLOAD"
        )
        assert await scalar(a, "SELECT count(*) FROM jobs WHERE document_id = %s", (d3["document_id"],)) == 0
        await a.close()

    run_async(run())


def test_get_document_returns_review_task_id_only_when_needs_review_and_uploader_403(
    dsn, tmp_path
):
    async def run():
        a = await admin(dsn)
        t = str(await add_tenant(a))
        doc_nr = str(uuid.uuid4())
        doc_q = str(uuid.uuid4())
        task_id = str(uuid.uuid4())
        await a.execute(
            """INSERT INTO documents (id, tenant_id, sha256, file_key, source, status)
               VALUES (%s, %s, %s, %s, 'upload', 'NEEDS_REVIEW'),
                      (%s, %s, %s, %s, 'upload', 'QUEUED')""",
            (
                doc_nr,
                t,
                hashlib.sha256(b"nr").digest(),
                f"{t}/{doc_nr}/nr.pdf",
                doc_q,
                t,
                hashlib.sha256(b"q").digest(),
                f"{t}/{doc_q}/q.pdf",
            ),
        )
        await a.execute(
            """INSERT INTO review_tasks (id, tenant_id, document_id, run_no, round, level, status)
               VALUES (%s, %s, %s, 1, 1, 1, 'open')""",
            (task_id, t, doc_nr),
        )
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            app = create_app(_make_settings(dsn, tmp_path), pool=pool, storage=LocalStorage(tmp_path))
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    uploader_headers = _auth_headers(t, role="uploader")
                    reviewer_headers = _auth_headers(t, role="reviewer")

                    r_nr = await client.get(f"/documents/{doc_nr}", headers=uploader_headers)
                    assert r_nr.status_code == 200
                    assert r_nr.json()["review_task_id"] == task_id

                    r_q = await client.get(f"/documents/{doc_q}", headers=uploader_headers)
                    assert r_q.status_code == 200
                    assert r_q.json()["review_task_id"] is None

                    # Uploader without reviewer role is denied on review task endpoint
                    r_forbidden = await client.get(
                        f"/review-tasks/{task_id}", headers=uploader_headers
                    )
                    assert r_forbidden.status_code == 403

                    r_ok = await client.get(f"/review-tasks/{task_id}", headers=reviewer_headers)
                    assert r_ok.status_code == 200
        finally:
            await pool.close()

    run_async(run())


def test_reclassify_only_from_needs_review_and_writes_document_reclassified_audit(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t = str(await add_tenant(a))
        doc_nr = str(uuid.uuid4())
        doc_app = str(uuid.uuid4())
        doc_q = str(uuid.uuid4())
        await a.execute(
            """INSERT INTO documents (id, tenant_id, sha256, file_key, source, status, doc_type)
               VALUES (%s, %s, %s, %s, 'upload', 'NEEDS_REVIEW', 'non_invoice'),
                      (%s, %s, %s, %s, 'upload', 'APPROVED', 'invoice'),
                      (%s, %s, %s, %s, 'upload', 'QUEUED', 'invoice')""",
            (
                doc_nr,
                t,
                hashlib.sha256(b"re-nr").digest(),
                f"{t}/{doc_nr}/nr.pdf",
                doc_app,
                t,
                hashlib.sha256(b"re-app").digest(),
                f"{t}/{doc_app}/app.pdf",
                doc_q,
                t,
                hashlib.sha256(b"re-q").digest(),
                f"{t}/{doc_q}/q.pdf",
            ),
        )
        await a.execute(
            """INSERT INTO review_tasks (id, tenant_id, document_id, run_no, round, level, status)
               VALUES (%s, %s, %s, 1, 1, 1, 'open')""",
            (str(uuid.uuid4()), t, doc_nr),
        )
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            app = create_app(_make_settings(dsn, tmp_path), pool=pool, storage=LocalStorage(tmp_path))
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    headers = _auth_headers(t, role="reviewer")

                    r_ok = await client.post(
                        f"/documents/{doc_nr}/reclassify",
                        headers=headers,
                        json={"doc_type": "invoice"},
                    )
                    assert r_ok.status_code == 200
                    assert r_ok.json()["status"] == "QUEUED"
                    assert r_ok.json()["doc_type"] == "invoice"

                    r_app = await client.post(
                        f"/documents/{doc_app}/reclassify",
                        headers=headers,
                        json={"doc_type": "invoice"},
                    )
                    assert r_app.status_code == 409

                    r_q = await client.post(
                        f"/documents/{doc_q}/reclassify",
                        headers=headers,
                        json={"doc_type": "invoice"},
                    )
                    assert r_q.status_code == 409
        finally:
            await pool.close()

        a2 = await admin(dsn)
        audit_payload = await scalar(
            a2,
            "SELECT payload FROM audit_log WHERE document_id = %s AND action = 'document.reclassified'",
            (doc_nr,),
        )
        assert audit_payload is not None
        assert audit_payload["old_doc_type"] == "non_invoice"
        assert audit_payload["new_doc_type"] == "invoice"
        assert "content" not in audit_payload
        assert await scalar(a2, "SELECT status FROM documents WHERE id = %s", (doc_app,)) == "APPROVED"
        assert await scalar(a2, "SELECT count(*) FROM jobs WHERE document_id = %s", (doc_app,)) == 0
        await a2.close()

    run_async(run())
