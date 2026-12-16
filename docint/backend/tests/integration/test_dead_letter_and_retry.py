"""Integration tests for dead-letter queue, retry/reprocess, and queue dashboard (M7.3)."""

import hashlib
import uuid

import httpx
import pytest
from helpers import add_tenant, admin, run_async, scalar
from psycopg_pool import AsyncConnectionPool

from app.api.auth import sign_token
from app.api.main import create_app
from app.core.config import Settings
from app.storage import LocalStorage

pytestmark = pytest.mark.integration

AUTH_SECRET = "m73-auth-secret"


def _auth(tenant_id: str, role: str = "admin") -> dict[str, str]:
    tok = sign_token(
        tenant_id=tenant_id, user_id=str(uuid.uuid4()), role=role, secret=AUTH_SECRET
    )
    return {"Authorization": f"Bearer {tok}"}


async def _seed_doc(
    conn,
    tenant_id: str,
    *,
    tag: str,
    status: str,
    failure_reason: str | None = None,
) -> str:
    doc_id = str(uuid.uuid4())
    sha = hashlib.sha256(tag.encode("utf-8")).digest()
    await conn.execute(
        """INSERT INTO documents (id, tenant_id, sha256, file_key, source, status, failure_reason)
           VALUES (%s, %s, %s, %s, 'upload', %s, %s)""",
        (doc_id, tenant_id, sha, f"{tenant_id}/{doc_id}/doc.pdf", status, failure_reason),
    )
    return doc_id


async def _seed_job(
    conn,
    tenant_id: str,
    doc_id: str,
    *,
    run_no: int = 1,
    status: str = "queued",
    attempts: int = 0,
    last_error: str | None = None,
) -> int:
    row = await (
        await conn.execute(
            """INSERT INTO jobs (tenant_id, document_id, run_no, kind, dedup_key, status,
                                 attempts, last_error)
               VALUES (%s, %s, %s, 'process', %s, %s, %s, %s)
               RETURNING id""",
            (
                tenant_id,
                doc_id,
                run_no,
                f"process:{doc_id}:{run_no}",
                status,
                attempts,
                last_error,
            ),
        )
    ).fetchone()
    return int(row[0])


def test_dead_letter_listing_retry_reprocess_and_dashboard(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        t_b = str(await add_tenant(a))

        doc_dead = await _seed_doc(
            a, t_a, tag="a-dead", status="QUARANTINED", failure_reason="TimeoutError"
        )
        dead_job_id = await _seed_job(
            a, t_a, doc_dead, status="dead", attempts=3, last_error="TimeoutError"
        )
        doc_queued = await _seed_doc(a, t_a, tag="a-queued", status="QUEUED")
        await _seed_job(a, t_a, doc_queued, status="queued")
        doc_review = await _seed_doc(a, t_a, tag="a-review", status="NEEDS_REVIEW")
        await _seed_job(a, t_a, doc_review, status="done")
        doc_quarantined_no_job = await _seed_doc(
            a, t_a, tag="a-av", status="QUARANTINED", failure_reason="antivirus:eicar"
        )

        doc_b = await _seed_doc(
            a, t_b, tag="b-dead", status="QUARANTINED", failure_reason="TenantBError"
        )
        await _seed_job(a, t_b, doc_b, status="dead", attempts=3, last_error="TenantBError")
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
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as client:
                    admin_headers = _auth(t_a, "admin")
                    reviewer_headers = _auth(t_a, "reviewer")

                    # Non-admin cannot access dead-letter, dashboard, or retry/reprocess
                    assert (
                        await client.get("/admin/dead-letter", headers=reviewer_headers)
                    ).status_code == 403
                    assert (
                        await client.get("/admin/dashboard/queues", headers=reviewer_headers)
                    ).status_code == 403
                    assert (
                        await client.post(
                            f"/admin/documents/{doc_dead}/retry", headers=reviewer_headers
                        )
                    ).status_code == 403

                    # Dead-letter listing is tenant-isolated and includes error details
                    dlq = await client.get("/admin/dead-letter", headers=admin_headers)
                    assert dlq.status_code == 200
                    items = dlq.json()
                    assert len(items) == 1
                    assert items[0]["job_id"] == dead_job_id
                    assert items[0]["document_id"] == doc_dead
                    assert items[0]["last_error"] == "TimeoutError"
                    assert items[0]["document_status"] == "QUARANTINED"

                    # Queue & failure dashboard aggregates tenant counts
                    dash = await client.get("/admin/dashboard/queues", headers=admin_headers)
                    assert dash.status_code == 200
                    djson = dash.json()
                    assert djson["jobs_by_status"] == {
                        "queued": 1,
                        "running": 0,
                        "done": 1,
                        "dead": 1,
                    }
                    assert djson["documents_by_status"]["QUARANTINED"] == 2
                    assert djson["documents_by_status"]["QUEUED"] == 1
                    assert djson["documents_by_status"]["NEEDS_REVIEW"] == 1
                    assert djson["dead_letter_count"] == 1
                    assert djson["oldest_queued_age_seconds"] is not None
                    assert djson["failure_reasons"] == [{"error": "TimeoutError", "count": 1}]

                    # Cross-tenant retry/reprocess returns 404 via RLS
                    assert (
                        await client.post(
                            f"/admin/documents/{doc_b}/retry", headers=admin_headers
                        )
                    ).status_code == 404
                    assert (
                        await client.post(
                            f"/admin/documents/{doc_b}/reprocess", headers=admin_headers
                        )
                    ).status_code == 404

                    # Retry re-queues the dead job (same run_no, attempts=0) and clears failure
                    retry_res = await client.post(
                        f"/admin/documents/{doc_dead}/retry", headers=admin_headers
                    )
                    assert retry_res.status_code == 200
                    assert retry_res.json() == {
                        "document_id": doc_dead,
                        "status": "QUEUED",
                        "run_no": 1,
                        "job_id": dead_job_id,
                    }

                    # Dead-letter list is now empty for tenant A
                    assert (
                        await client.get("/admin/dead-letter", headers=admin_headers)
                    ).json() == []

                    # Retry on quarantined doc with no dead job bumps run_no and creates a job
                    retry_no_job = await client.post(
                        f"/admin/documents/{doc_quarantined_no_job}/retry", headers=admin_headers
                    )
                    assert retry_no_job.status_code == 200
                    assert retry_no_job.json()["run_no"] == 2
                    assert retry_no_job.json()["status"] == "QUEUED"

                    # Reprocess on NEEDS_REVIEW bumps current_run to 2 and creates a fresh job
                    reproc_res = await client.post(
                        f"/admin/documents/{doc_review}/reprocess", headers=admin_headers
                    )
                    assert reproc_res.status_code == 200
                    assert reproc_res.json()["run_no"] == 2
                    assert reproc_res.json()["status"] == "QUEUED"
        finally:
            await pool.close()

        a = await admin(dsn)
        assert (
            await scalar(a, "SELECT status FROM documents WHERE id = %s", (doc_dead,)) == "QUEUED"
        )
        assert (
            await scalar(a, "SELECT failure_reason FROM documents WHERE id = %s", (doc_dead,))
            is None
        )
        assert (
            await scalar(a, "SELECT status FROM jobs WHERE id = %s", (dead_job_id,)) == "queued"
        )
        assert (
            await scalar(a, "SELECT attempts FROM jobs WHERE id = %s", (dead_job_id,)) == 0
        )
        assert (
            await scalar(a, "SELECT last_error FROM jobs WHERE id = %s", (dead_job_id,)) is None
        )
        assert (
            await scalar(a, "SELECT current_run FROM documents WHERE id = %s", (doc_review,))
            == 2
        )
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM audit_log WHERE document_id = %s AND action = 'document.retried'",
                (doc_dead,),
            )
            == 1
        )
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM audit_log WHERE document_id = %s AND action = 'document.reprocessed'",
                (doc_review,),
            )
            == 1
        )
        # Tenant B's dead job remains untouched
        assert (
            await scalar(a, "SELECT status FROM jobs WHERE document_id = %s", (doc_b,)) == "dead"
        )
        await a.close()

    run_async(run())
