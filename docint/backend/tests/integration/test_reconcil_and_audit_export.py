"""Integration tests for reconciliation check and write-once audit export (M8.3)."""

import hashlib
import json
import uuid
from typing import Any

import httpx
import pytest
from helpers import add_document, add_tenant, admin, run_async
from psycopg_pool import AsyncConnectionPool

from app.api.auth import sign_token
from app.api.deps import tenant_tx
from app.api.main import create_app
from app.audit import write_audit_event
from app.core.config import Settings
from app.reconciliation import reconcile_tenant_outbox
from app.storage import LocalStorage

pytestmark = pytest.mark.integration

AUTH_SECRET = "m83-auth-secret"


class _MockSink:
    def __init__(self, known: dict[str, str]) -> None:
        self.name = "tally"
        self.known = known

    async def exists(self, idempotency_key: str) -> str | None:
        return self.known.get(idempotency_key)

    async def publish(self, payload: dict[str, Any], idempotency_key: str) -> str:
        raise NotImplementedError


async def _seed_extraction(conn, tenant_id: str, doc_id: str) -> str:
    ext_id = str(uuid.uuid4())
    await conn.execute(
        """INSERT INTO extractions
           (id, tenant_id, document_id, run_no, stage, revision,
            schema_version, prompt_version, model, data, signals, issues)
           VALUES (%s, %s, %s, 1, 'model', 0, 'inv-1.0', 'invoice-v1', 'fake',
                   '{}'::jsonb, '{}'::jsonb, '[]'::jsonb)""",
        (ext_id, tenant_id, doc_id),
    )
    return ext_id


async def _seed_approved(conn, tenant_id: str) -> str:
    doc_id = str(await add_document(conn, tenant_id))
    await conn.execute("UPDATE documents SET status = 'APPROVED' WHERE id = %s", (doc_id,))
    return doc_id


def test_reconciliation_detects_matched_missing_unsynced_and_mismatched(dsn):
    async def run() -> None:
        a = await admin(dsn)
        t = str(await add_tenant(a))

        d_ok = await _seed_approved(a, t)
        e_ok = await _seed_extraction(a, t, d_ok)
        k_ok = f"{t}:{d_ok}:{e_ok}:tally"
        await a.execute(
            """INSERT INTO outbox
               (id, tenant_id, document_id, extraction_id, sink, idempotency_key,
                payload, status, external_ref)
               VALUES (%s, %s, %s, %s, 'tally', %s, '{}'::jsonb, 'sent', 'VCH-1')""",
            (str(uuid.uuid4()), t, d_ok, e_ok, k_ok),
        )

        # Approved doc with no outbox row
        d_no_outbox = await _seed_approved(a, t)

        # Outbox still pending
        d_pending = await _seed_approved(a, t)
        e_pending = await _seed_extraction(a, t, d_pending)
        await a.execute(
            """INSERT INTO outbox
               (id, tenant_id, document_id, extraction_id, sink, idempotency_key,
                payload, status)
               VALUES (%s, %s, %s, %s, 'tally', %s, '{}'::jsonb, 'pending')""",
            (str(uuid.uuid4()), t, d_pending, e_pending, f"{t}:{d_pending}:{e_pending}:tally"),
        )

        # Outbox marked sent, but missing in sink
        d_missing_sink = await _seed_approved(a, t)
        e_missing_sink = await _seed_extraction(a, t, d_missing_sink)
        k_missing_sink = f"{t}:{d_missing_sink}:{e_missing_sink}:tally"
        await a.execute(
            """INSERT INTO outbox
               (id, tenant_id, document_id, extraction_id, sink, idempotency_key,
                payload, status, external_ref)
               VALUES (%s, %s, %s, %s, 'tally', %s, '{}'::jsonb, 'sent', 'VCH-GONE')""",
            (str(uuid.uuid4()), t, d_missing_sink, e_missing_sink, k_missing_sink),
        )
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            async with tenant_tx(pool, t) as conn:
                report = await reconcile_tenant_outbox(conn, _MockSink({k_ok: "VCH-1"}))
        finally:
            await pool.close()

        assert report.ok is False
        assert report.checked == 3
        assert report.matched == 1
        assert report.missing_outbox == [d_no_outbox]
        assert len(report.unsynced_outbox) == 1
        assert report.unsynced_outbox[0]["document_id"] == d_pending
        assert len(report.missing_in_sink) == 1
        assert report.missing_in_sink[0]["document_id"] == d_missing_sink
        assert report.ref_mismatch == []

    run_async(run())


def test_audit_export_is_write_once_and_tenant_isolated(dsn, tmp_path):
    async def run() -> None:
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        t_b = str(await add_tenant(a))
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            async with tenant_tx(pool, t_a) as conn:
                await write_audit_event(
                    conn,
                    tenant_id=t_a,
                    actor_type="user",
                    actor_id="u-a",
                    action="document.approved",
                    payload={"note": "tenant-a"},
                )
            async with tenant_tx(pool, t_b) as conn:
                await write_audit_event(
                    conn,
                    tenant_id=t_b,
                    actor_type="user",
                    actor_id="u-b",
                    action="document.rejected",
                    payload={"note": "tenant-b"},
                )

            storage = LocalStorage(tmp_path)
            app = create_app(
                Settings(database_url=dsn, storage_root=str(tmp_path), auth_secret=AUTH_SECRET),
                pool=pool,
                storage=storage,
            )
            tok_a = sign_token(
                tenant_id=t_a, user_id=str(uuid.uuid4()), role="admin", secret=AUTH_SECRET
            )
            headers_a = {"Authorization": f"Bearer {tok_a}"}

            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as client:
                    res = await client.post(
                        "/admin/audit-export",
                        json={"batch_label": "2026-12-12-close"},
                        headers=headers_a,
                    )
                    assert res.status_code == 201
                    body = res.json()
                    assert body["row_count"] == 1

                    # Second export with the same key is rejected (write-once -> 409)
                    dup = await client.post(
                        "/admin/audit-export",
                        json={"batch_label": "2026-12-12-close"},
                        headers=headers_a,
                    )
                    assert dup.status_code == 409

            raw_jsonl = storage.get_bytes(body["object_key"])
            assert hashlib.sha256(raw_jsonl).hexdigest() == body["sha256"]
            rows = [json.loads(line) for line in raw_jsonl.decode("utf-8").splitlines()]
            assert len(rows) == 1
            assert rows[0]["tenant_id"] == t_a
            assert rows[0]["payload"]["note"] == "tenant-a"
        finally:
            await pool.close()

    run_async(run())
