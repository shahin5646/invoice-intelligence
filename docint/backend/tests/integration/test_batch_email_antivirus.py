"""Integration tests for batch upload, inbound email webhook, and antivirus scanning (M7.2)."""

import base64
import hashlib
import json
import time
import uuid

import httpx
import pytest
from helpers import add_tenant, admin, run_async, scalar
from psycopg_pool import AsyncConnectionPool

from app.antivirus import EICAR_SIGNATURE
from app.api.auth import sign_token
from app.api.main import create_app
from app.api.routes_inbound import sign_webhook
from app.core.config import Settings
from app.storage import LocalStorage

pytestmark = pytest.mark.integration

AUTH_SECRET = "m72-auth-secret"
WEBHOOK_SECRET = "m72-webhook-secret"


def _auth(tenant_id: str, role: str = "uploader") -> dict[str, str]:
    tok = sign_token(tenant_id=tenant_id, user_id=str(uuid.uuid4()), role=role, secret=AUTH_SECRET)
    return {"Authorization": f"Bearer {tok}"}


def test_batch_upload_registers_and_dedups(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t = str(await add_tenant(a))
        await a.close()

        b1 = b"invoice-one"
        b2 = b"invoice-two"
        s1 = hashlib.sha256(b1).hexdigest()
        s2 = hashlib.sha256(b2).hexdigest()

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
                    headers = _auth(t, "uploader")
                    # Pre-register b1
                    r0 = await client.post(
                        "/documents",
                        json={"sha256": s1, "size_bytes": len(b1), "filename": "one.pdf"},
                        headers=headers,
                    )
                    assert r0.status_code == 201

                    # Batch with duplicate s1 + new s2
                    rb = await client.post(
                        "/batches",
                        json={
                            "items": [
                                {"sha256": s1, "size_bytes": len(b1), "filename": "one-dup.pdf"},
                                {"sha256": s2, "size_bytes": len(b2), "filename": "two.pdf"},
                            ]
                        },
                        headers=headers,
                    )
                    assert rb.status_code == 201
                    items = rb.json()["items"]
                    assert len(items) == 2
                    assert items[0]["duplicate"] is True and items[0]["upload_url"] is None
                    assert items[1]["duplicate"] is False and items[1]["upload_url"] is not None
        finally:
            await pool.close()

        a = await admin(dsn)
        assert await scalar(a, "SELECT count(*) FROM documents WHERE tenant_id = %s", (t,)) == 2
        assert (
            await scalar(
                a, "SELECT count(*) FROM documents WHERE tenant_id = %s AND source = 'batch'", (t,)
            )
            == 1
        )
        await a.close()

    run_async(run())


class _MemStorage:
    def __init__(self) -> None:
        self._data: dict[str, bytes] = {}

    def put_bytes(self, key: str, data: bytes) -> None:
        self._data[key] = data

    def get_bytes(self, key: str) -> bytes:
        return self._data[key]

    def iter_chunks(self, key: str, chunk_size: int = 65536):
        data = self._data[key]
        for i in range(0, len(data), chunk_size):
            yield data[i : i + chunk_size]

    def presign_put(
        self,
        key: str,
        content_type: str = "application/pdf",
        expires_in: int = 900,
        content_length: int | None = None,
    ) -> str:
        return f"memory://put/{key}"

    def presign_get(self, key: str, expires_in: int = 900) -> str:
        return f"memory://get/{key}"


def test_antivirus_upload_complete_quarantines_eicar(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t = str(await add_tenant(a))
        await a.close()

        sha = hashlib.sha256(EICAR_SIGNATURE).hexdigest()
        storage = _MemStorage()
        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            app = create_app(
                Settings(database_url=dsn, storage_root=str(tmp_path), auth_secret=AUTH_SECRET),
                pool=pool,
                storage=storage,
            )
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    headers = _auth(t, "uploader")
                    reg = await client.post(
                        "/documents",
                        json={"sha256": sha, "size_bytes": len(EICAR_SIGNATURE), "filename": "eicar.pdf"},
                        headers=headers,
                    )
                    assert reg.status_code == 201
                    doc = reg.json()
                    storage.put_bytes(doc["file_key"], EICAR_SIGNATURE)

                    comp = await client.post(f"/documents/{doc['document_id']}/complete", headers=headers)
                    assert comp.status_code == 422
                    assert comp.json()["detail"].startswith("antivirus:")
        finally:
            await pool.close()

        a = await admin(dsn)
        assert (
            await scalar(a, "SELECT status FROM documents WHERE id = %s", (doc["document_id"],))
            == "QUARANTINED"
        )
        assert await scalar(a, "SELECT count(*) FROM jobs WHERE document_id = %s", (doc["document_id"],)) == 0
        await a.close()

    run_async(run())


def test_inbound_email_signature_spf_dkim_allowlist_antivirus_and_ingest(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t = str(await add_tenant(a))
        await a.execute(
            "UPDATE tenants SET config = %s::jsonb WHERE id = %s",
            (json.dumps({"allowed_senders": ["@vendor.example"]}), t),
        )
        await a.close()

        storage = LocalStorage(tmp_path)
        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            app = create_app(
                Settings(
                    database_url=dsn,
                    storage_root=str(tmp_path),
                    auth_secret=AUTH_SECRET,
                    inbound_webhook_secret=WEBHOOK_SECRET,
                ),
                pool=pool,
                storage=storage,
            )
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:

                    def signed_post(payload: dict, *, ts_offset: int = 0, sig_override: str | None = None):
                        raw = json.dumps(payload).encode("utf-8")
                        ts = int(time.time()) + ts_offset
                        sig = sig_override or sign_webhook(raw, ts, WEBHOOK_SECRET)
                        return client.post(
                            "/inbound/email",
                            content=raw,
                            headers={
                                "Content-Type": "application/json",
                                "X-Webhook-Timestamp": str(ts),
                                "X-Webhook-Signature": sig,
                            },
                        )

                    clean_b64 = base64.b64encode(b"%PDF-1.4 email invoice").decode("ascii")
                    base_payload = {
                        "recipient": f"invoices+{t}@ingest.docint.local",
                        "sender": "billing@vendor.example",
                        "spf_pass": True,
                        "dkim_pass": True,
                        "attachments": [
                            {
                                "filename": "inv.pdf",
                                "content_type": "application/pdf",
                                "content_base64": clean_b64,
                            }
                        ],
                    }

                    # 1. Invalid signature -> 401; expired timestamp -> 401
                    assert (await signed_post(base_payload, sig_override="deadbeef")).status_code == 401
                    assert (await signed_post(base_payload, ts_offset=-600)).status_code == 401

                    # 2. Failed SPF/DKIM -> 403
                    assert (await signed_post({**base_payload, "spf_pass": False})).status_code == 403

                    # 3. Sender not in allow-list -> 403
                    assert (
                        await signed_post({**base_payload, "sender": "attacker@evil.example"})
                    ).status_code == 403

                    # 4. EICAR attachment -> quarantined, 0 jobs
                    eicar_b64 = base64.b64encode(EICAR_SIGNATURE).decode("ascii")
                    av_res = await signed_post(
                        {
                            **base_payload,
                            "attachments": [
                                {
                                    "filename": "bad.pdf",
                                    "content_type": "application/pdf",
                                    "content_base64": eicar_b64,
                                }
                            ],
                        }
                    )
                    assert av_res.status_code == 200
                    assert av_res.json()["items"][0]["status"] == "QUARANTINED"

                    # 5. Clean signed email -> QUEUED + process job
                    ok_res = await signed_post(base_payload)
                    assert ok_res.status_code == 200
                    ok_item = ok_res.json()["items"][0]
                    assert ok_item["status"] == "QUEUED"
        finally:
            await pool.close()

        a = await admin(dsn)
        job_count = await scalar(
            a, "SELECT count(*) FROM jobs WHERE document_id = %s", (ok_item["document_id"],)
        )
        assert job_count == 1
        assert await scalar(a, "SELECT count(*) FROM jobs WHERE tenant_id = %s", (t,)) == 1
        await a.close()

    run_async(run())
