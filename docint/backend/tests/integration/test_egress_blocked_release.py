"""Integration tests for EGRESS_BLOCKED status, guarded release, malware QUARANTINED, and reclassify."""

import hashlib
import uuid

import httpx
import pytest
from helpers import add_tenant, admin, run_async, scalar
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.antivirus import EICAR_SIGNATURE
from app.api.auth import sign_token
from app.api.main import create_app
from app.core.config import Settings
from app.extraction.egress import RemoteEgressBlockedError
from app.graph.services import GraphServices
from app.storage import LocalStorage

pytestmark = pytest.mark.integration

AUTH_SECRET = "egress-test-auth-secret-32-chars!"


def _auth(tenant_id: str, user_id: str | None = None, role: str = "admin") -> dict[str, str]:
    tok = sign_token(
        tenant_id=tenant_id,
        user_id=user_id or str(uuid.uuid4()),
        role=role,
        secret=AUTH_SECRET,
    )
    return {"Authorization": f"Bearer {tok}"}


def test_egress_blocked_release_flow_and_malware_quarantine(dsn, tmp_path, monkeypatch):
    async def run():
        a = await admin(dsn)
        t_id = str(await add_tenant(a))
        doc_egress = str(uuid.uuid4())
        await a.execute(
            """INSERT INTO documents (id, tenant_id, sha256, file_key, source, status)
               VALUES (%s, %s, %s, %s, 'upload', 'PROCESSING')""",
            (doc_egress, t_id, hashlib.sha256(b"real-doc").digest(), f"{t_id}/{doc_egress}/doc.pdf"),
        )
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        storage = LocalStorage(tmp_path)
        try:
            # 1. Worker/GraphServices quarantine on RemoteEgressBlockedError -> EGRESS_BLOCKED
            svc = GraphServices(pool=pool, storage=storage, model=None)
            await svc.quarantine(
                {"doc_id": doc_egress, "tenant_id": t_id, "run_no": 1},
                "extract",
                repr(RemoteEgressBlockedError("remote model not approved for real data (Q4)")),
            )
            a2 = await admin(dsn)
            assert (
                await scalar(a2, "SELECT status FROM documents WHERE id = %s", (doc_egress,))
                == "EGRESS_BLOCKED"
            )
            await a2.close()

            # 2. Config unchanged (remote endpoint, flag false, allowlist empty) -> stays blocked
            monkeypatch.setenv("OPENAI_BASE_URL", "https://api.inmetech.com/v1")
            monkeypatch.setenv("ALLOW_REMOTE_LLM_ON_REAL_DATA", "false")
            monkeypatch.setenv("LLM_ALLOWED_HOSTS", "")
            blocked_settings = Settings(
                database_url=dsn,
                storage_root=str(tmp_path),
                auth_secret=AUTH_SECRET,
                llm_provider="openai",
                llm_allowed_hosts=(),
            )
            app_blocked = create_app(blocked_settings, pool=pool, storage=storage)
            actor_id = str(uuid.uuid4())
            headers = _auth(t_id, user_id=actor_id, role="admin")
            async with app_blocked.router.lifespan_context(app_blocked):
                transport = httpx.ASGITransport(app=app_blocked)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    eb = await client.get("/admin/egress-blocked", headers=headers)
                    assert eb.status_code == 200
                    eb_json = eb.json()
                    assert eb_json["release_allowed"] is False
                    assert eb_json["endpoint_host"] == "api.inmetech.com"
                    assert [item["document_id"] for item in eb_json["items"]] == [doc_egress]

                    rel_fail = await client.post(
                        f"/admin/documents/{doc_egress}/release-egress", headers=headers
                    )
                    assert rel_fail.status_code == 409

                    retry_fail = await client.post(
                        f"/admin/documents/{doc_egress}/retry", headers=headers
                    )
                    assert retry_fail.status_code == 409

            a3 = await admin(dsn)
            assert (
                await scalar(a3, "SELECT status FROM documents WHERE id = %s", (doc_egress,))
                == "EGRESS_BLOCKED"
            )
            await a3.close()

            # 3. Config changed (host added to LLM_ALLOWED_HOSTS) -> release succeeds + audit
            allowed_settings = Settings(
                database_url=dsn,
                storage_root=str(tmp_path),
                auth_secret=AUTH_SECRET,
                llm_provider="openai",
                llm_allowed_hosts=("api.inmetech.com",),
            )
            app_allowed = create_app(allowed_settings, pool=pool, storage=storage)
            async with app_allowed.router.lifespan_context(app_allowed):
                transport = httpx.ASGITransport(app=app_allowed)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    eb2 = await client.get("/admin/egress-blocked", headers=headers)
                    assert eb2.status_code == 200
                    assert eb2.json()["release_allowed"] is True

                    rel_ok = await client.post(
                        f"/admin/documents/{doc_egress}/release-egress", headers=headers
                    )
                    assert rel_ok.status_code == 200
                    assert rel_ok.json()["status"] == "QUEUED"
                    assert rel_ok.json()["run_no"] == 2

                    # 4. Malware quarantine still sets QUARANTINED
                    reg = await client.post(
                        "/documents",
                        headers=headers,
                        json={
                            "sha256": hashlib.sha256(EICAR_SIGNATURE).hexdigest(),
                            "size_bytes": len(EICAR_SIGNATURE),
                            "filename": "eicar.pdf",
                        },
                    )
                    assert reg.status_code == 201
                    mal_id = reg.json()["document_id"]
                    mal_key = reg.json()["file_key"]
                    orig_iter = storage.iter_chunks
                    monkeypatch.setattr(
                        storage,
                        "iter_chunks",
                        lambda key: [EICAR_SIGNATURE] if key == mal_key else orig_iter(key),
                    )
                    comp = await client.post(f"/documents/{mal_id}/complete", headers=headers)
                    assert comp.status_code == 422
                    assert comp.json()["detail"].startswith("antivirus:")

            async with await AsyncConnection.connect(dsn, row_factory=dict_row) as conn:
                mal_row = await (
                    await conn.execute("SELECT status FROM documents WHERE id = %s", (mal_id,))
                ).fetchone()
                assert mal_row is not None and mal_row["status"] == "QUARANTINED"
                audit_row = await (
                    await conn.execute(
                        """SELECT actor_id, action, payload
                           FROM audit_log
                           WHERE document_id = %s AND action = 'egress.released'""",
                        (doc_egress,),
                    )
                ).fetchone()
                assert audit_row is not None
                assert str(audit_row["actor_id"]) == actor_id
                assert audit_row["payload"]["endpoint_host"] == "api.inmetech.com"
                assert "content" not in audit_row["payload"]
        finally:
            await pool.close()

    run_async(run())


def test_forced_invoice_reclassify_on_real_doc_still_blocks_egress(dsn, tmp_path, monkeypatch):
    from langgraph.checkpoint.memory import MemorySaver

    from app.graph.builder import Policy, build_graph
    from app.graph.runner import run_job

    async def run():
        monkeypatch.setenv("ALLOW_REMOTE_LLM_ON_REAL_DATA", "false")
        monkeypatch.setenv("LLM_ALLOWED_HOSTS", "")
        a = await admin(dsn)
        t_id = str(await add_tenant(a))
        doc_id = str(uuid.uuid4())
        file_key = f"{t_id}/{doc_id}/real.pdf"
        raw_bytes = b"%PDF-1.4 non-synthetic real invoice content"
        await a.execute(
            """INSERT INTO documents (id, tenant_id, sha256, file_key, source, status, doc_type, current_run)
               VALUES (%s, %s, %s, %s, 'upload', 'QUEUED', 'invoice', 2)""",
            (doc_id, t_id, hashlib.sha256(raw_bytes).digest(), file_key),
        )
        await a.close()

        storage = LocalStorage(tmp_path)
        storage.put_bytes(file_key, raw_bytes)
        ocr_key = f"{t_id}/{doc_id}/ocr_2.json"
        import json

        storage.put_bytes(
            ocr_key,
            json.dumps(
                {
                    "page_count": 1,
                    "source": "digital",
                    "lines": [
                        {
                            "line_id": "p1.1",
                            "page": 1,
                            "bbox": [0.1, 0.1, 0.5, 0.2],
                            "text": "Some document text",
                            "conf": 0.99,
                            "source": "digital",
                        }
                    ],
                }
            ).encode("utf-8"),
        )

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            svc = GraphServices(
                pool=pool,
                storage=storage,
                model=object(),
                remote_llm_egress=True,
                allow_remote_llm_on_real_data=False,
            )

            async def _fake_preprocess(s):
                return {}

            async def _fake_read(s):
                return {"ocr_key": ocr_key}

            svc.preprocess = _fake_preprocess  # type: ignore[method-assign]
            svc.read = _fake_read  # type: ignore[method-assign]

            graph = build_graph(svc, Policy(), MemorySaver())
            job = {
                "document_id": doc_id,
                "tenant_id": t_id,
                "run_no": 2,
                "kind": "process",
                "payload": {"doc_type": "invoice"},
            }
            doc = {"file_key": file_key, "current_run": 2, "status": "QUEUED"}
            await run_job(graph, job, doc)

            a2 = await admin(dsn)
            assert (
                await scalar(a2, "SELECT status FROM documents WHERE id = %s", (doc_id,))
                == "EGRESS_BLOCKED"
            )
            await a2.close()
        finally:
            await pool.close()

    run_async(run())
