"""Integration tests for review API: double submit, atomic commit/rollback, role, version, override."""

import json
import uuid

import httpx
import pytest
from helpers import add_document, add_tenant, admin, run_async, scalar
from psycopg_pool import AsyncConnectionPool

from app.api.auth import sign_token
from app.api.main import create_app
from app.core.config import Settings
from app.storage import LocalStorage

pytestmark = pytest.mark.integration

AUTH_SECRET = "review-test-secret"


def _auth(tenant_id: str, role: str = "reviewer") -> dict[str, str]:
    tok = sign_token(
        tenant_id=tenant_id,
        user_id=str(uuid.uuid4()),
        role=role,
        secret=AUTH_SECRET,
    )
    return {"Authorization": f"Bearer {tok}"}


def _valid_invoice_data(*, grand_total: str = "1000.00") -> dict:
    return {
        "document_kind": "tax_invoice",
        "supplier_name": "Acme BD Ltd",
        "supplier_tax_id": "1234567890101",
        "buyer_name": "Buyer Corp",
        "buyer_tax_id": None,
        "invoice_number": "INV-100",
        "invoice_date": "2026-12-01",
        "due_date": None,
        "currency": "BDT",
        "subtotal": "1000.00",
        "tax_lines": [],
        "grand_total": grand_total,
        "line_items": [
            {
                "description": "Consulting",
                "quantity": "1",
                "unit_price": "1000.00",
                "amount": "1000.00",
                "tax_rate": "0",
            }
        ],
    }


async def _seed_review_task(
    dsn: str,
    *,
    level: int = 1,
    grand_total: str = "1150.00",
    issues: list[dict] | None = None,
) -> tuple[str, str, str]:
    a = await admin(dsn)
    t = await add_tenant(a)
    d = await add_document(a, t)
    ext_id = uuid.uuid4()
    task_id = uuid.uuid4()
    signals = {
        "fields": {
            "grand_total": {
                "printed": grand_total,
                "boxes": [{"page": 1, "line_id": "p1.10", "bbox": [0.5, 0.8, 0.9, 0.85]}],
                "flags": [],
                "source": "model",
            }
        }
    }
    await a.execute(
        "UPDATE documents SET status = 'NEEDS_REVIEW', doc_type = 'invoice', jurisdiction = 'BD-VAT' "
        "WHERE id = %s",
        (d,),
    )
    await a.execute(
        """INSERT INTO extractions
           (id, tenant_id, document_id, run_no, stage, revision,
            schema_version, prompt_version, model, data, signals, issues)
           VALUES (%s, %s, %s, 1, 'model', 0, 'inv-1.0', 'invoice_v1', 'gpt-5.4-mini',
                   %s::jsonb, %s::jsonb, %s::jsonb)""",
        (
            ext_id,
            t,
            d,
            json.dumps(_valid_invoice_data(grand_total=grand_total)),
            json.dumps(signals),
            json.dumps(issues or []),
        ),
    )
    await a.execute(
        """INSERT INTO review_tasks
           (id, tenant_id, document_id, run_no, round, level, extraction_id, flagged)
           VALUES (%s, %s, %s, 1, 1, %s, %s, '[]'::jsonb)""",
        (task_id, t, d, level, ext_id),
    )
    await a.close()
    return str(t), str(d), str(task_id)


def test_decision_double_submit_has_no_second_effect(dsn, tmp_path):
    async def run():
        t, d, task_id = await _seed_review_task(dsn, level=1, grand_total="1000.00")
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
                    headers = _auth(t, "reviewer")
                    q = await client.get("/review-tasks?status=open", headers=headers)
                    assert q.status_code == 200
                    assert any(item["id"] == task_id for item in q.json()["items"])

                    detail = await client.get(f"/review-tasks/{task_id}", headers=headers)
                    assert detail.status_code == 200
                    assert detail.json()["version"] == 1

                    payload = {
                        "version": 1,
                        "decision": "approve",
                        "corrections": [
                            {
                                "field_path": "invoice_number",
                                "new_value": "INV-100A",
                                "reason_code": "ocr_misread",
                            }
                        ],
                        "active_seconds": 14,
                    }
                    r1 = await client.post(
                        f"/review-tasks/{task_id}/decision", json=payload, headers=headers
                    )
                    assert r1.status_code == 200
                    assert r1.json()["version"] == 2
                    assert r1.json()["status"] == "resolved"

                    # Double submit (stale version or new version on resolved task) -> 409, no second effect
                    r2 = await client.post(
                        f"/review-tasks/{task_id}/decision", json=payload, headers=headers
                    )
                    assert r2.status_code == 409
                    r3 = await client.post(
                        f"/review-tasks/{task_id}/decision",
                        json={**payload, "version": 2},
                        headers=headers,
                    )
                    assert r3.status_code == 409
        finally:
            await pool.close()

        a = await admin(dsn)
        assert await scalar(a, "SELECT count(*) FROM corrections WHERE review_task_id = %s", (task_id,)) == 1
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM extractions WHERE document_id = %s AND stage = 'reviewed'",
                (d,),
            )
            == 1
        )
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM jobs WHERE document_id = %s AND kind = 'resume'",
                (d,),
            )
            == 1
        )
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM audit_log WHERE document_id = %s AND action = 'correction.applied'",
                (d,),
            )
            == 1
        )
        await a.close()

    run_async(run())


def test_decision_role_version_and_override_checks_atomic_rollback(dsn, tmp_path):
    async def run():
        # Totals mismatch (1000 != 850) triggers hard rule V09 on re-validation
        t, d, task_id = await _seed_review_task(
            dsn,
            level=2,
            grand_total="850.00",
            issues=[{"rule_id": "V09", "severity": "hard", "fields": ["grand_total"], "message": "mismatch"}],
        )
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
                    # Level 2 task rejects reviewer (403)
                    r_role = await client.post(
                        f"/review-tasks/{task_id}/decision",
                        json={"version": 1, "decision": "approve", "override_reason": "ok"},
                        headers=_auth(t, "reviewer"),
                    )
                    assert r_role.status_code == 403

                    # Approver without override_reason on failing hard rule -> 422 + full rollback
                    app_headers = _auth(t, "approver")
                    r_no_override = await client.post(
                        f"/review-tasks/{task_id}/decision",
                        json={
                            "version": 1,
                            "decision": "approve",
                            "corrections": [
                                {
                                    "field_path": "invoice_number",
                                    "new_value": "INV-100B",
                                    "reason_code": "wrong_field",
                                }
                            ],
                        },
                        headers=app_headers,
                    )
                    assert r_no_override.status_code == 422

                    # Verify nothing leaked from the rolled-back transaction
                    a = await admin(dsn)
                    assert (
                        await scalar(a, "SELECT status FROM review_tasks WHERE id = %s", (task_id,))
                        == "open"
                    )
                    assert (
                        await scalar(
                            a, "SELECT count(*) FROM corrections WHERE review_task_id = %s", (task_id,)
                        )
                        == 0
                    )
                    assert (
                        await scalar(a, "SELECT count(*) FROM jobs WHERE document_id = %s", (d,)) == 0
                    )
                    await a.close()

                    # Approver WITH override_reason succeeds and commits task + audit + resume job together
                    r_ok = await client.post(
                        f"/review-tasks/{task_id}/decision",
                        json={
                            "version": 1,
                            "decision": "approve",
                            "override_reason": "Verified rounding on paper copy",
                            "active_seconds": 25,
                        },
                        headers=app_headers,
                    )
                    assert r_ok.status_code == 200
                    assert r_ok.json()["status"] == "resolved"
        finally:
            await pool.close()

        a = await admin(dsn)
        assert await scalar(a, "SELECT status FROM review_tasks WHERE id = %s", (task_id,)) == "resolved"
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM audit_log WHERE document_id = %s AND action = 'rule.overridden'",
                (d,),
            )
            == 1
        )
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM jobs WHERE document_id = %s AND kind = 'resume'",
                (d,),
            )
            == 1
        )
        await a.close()

    run_async(run())
