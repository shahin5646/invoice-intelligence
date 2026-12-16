"""Security integration tests: login, RBAC permissions, document reads, reclassify, and RLS."""

import uuid

import httpx
import pytest
from helpers import add_document, add_tenant, admin, run_async, scalar
from psycopg_pool import AsyncConnectionPool

from app.api.auth import sign_token
from app.api.main import create_app
from app.core.config import Settings
from app.storage import LocalStorage

pytestmark = [pytest.mark.integration, pytest.mark.security]

AUTH_SECRET = "security-test-secret"


def test_login_and_document_permissions_and_cross_tenant_isolation(dsn, tmp_path):
    async def run():
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        t_b = str(await add_tenant(a))
        doc_a = str(await add_document(a, uuid.UUID(t_a)))
        await a.execute("UPDATE documents SET status = 'NEEDS_REVIEW' WHERE id = %s", (doc_a,))
        await a.close()

        settings = Settings(
            database_url=dsn,
            storage_root=str(tmp_path),
            auth_secret=AUTH_SECRET,
            auth_username="student",
            auth_password="correct-password",
            auth_tenant_id=t_a,
            auth_role="admin",
        )
        storage = LocalStorage(tmp_path)
        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            app = create_app(settings, pool=pool, storage=storage)
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    # 1. Wrong password rejected
                    bad_login = await client.post(
                        "/auth/login",
                        json={"username": "student", "password": "wrong-password"},
                    )
                    assert bad_login.status_code == 401

                    # 2. Valid login returns bearer token
                    good_login = await client.post(
                        "/auth/login",
                        json={"username": "student", "password": "correct-password"},
                    )
                    assert good_login.status_code == 200
                    login_body = good_login.json()
                    assert login_body["token_type"] == "bearer"
                    assert login_body["tenant_id"] == t_a

                    # 3. Unauthenticated request is rejected
                    unauth = await client.get(f"/documents/{doc_a}")
                    assert unauth.status_code == 401

                    # 4. Uploader can read document & page URL, but CANNOT reclassify (403)
                    uploader_tok = sign_token(
                        tenant_id=t_a,
                        user_id=str(uuid.uuid4()),
                        role="uploader",
                        secret=AUTH_SECRET,
                    )
                    up_headers = {"Authorization": f"Bearer {uploader_tok}"}
                    g_doc = await client.get(f"/documents/{doc_a}", headers=up_headers)
                    assert g_doc.status_code == 200
                    assert g_doc.json()["document_id"] == doc_a

                    g_page = await client.get(f"/documents/{doc_a}/pages/1", headers=up_headers)
                    assert g_page.status_code == 200
                    assert g_page.json()["expires_in"] == 300

                    r_forbidden = await client.post(
                        f"/documents/{doc_a}/reclassify",
                        json={"doc_type": "contract"},
                        headers=up_headers,
                    )
                    assert r_forbidden.status_code == 403

                    # 5. Reviewer CAN reclassify: bumps current_run and enqueues process job
                    reviewer_tok = sign_token(
                        tenant_id=t_a,
                        user_id=str(uuid.uuid4()),
                        role="reviewer",
                        secret=AUTH_SECRET,
                    )
                    rev_headers = {"Authorization": f"Bearer {reviewer_tok}"}
                    r_ok = await client.post(
                        f"/documents/{doc_a}/reclassify",
                        json={"doc_type": "contract"},
                        headers=rev_headers,
                    )
                    assert r_ok.status_code == 200
                    assert r_ok.json()["current_run"] == 2
                    assert r_ok.json()["doc_type"] == "contract"

                    # 6. Cross-tenant admin token gets 404 on every document endpoint
                    other_tok = sign_token(
                        tenant_id=t_b,
                        user_id=str(uuid.uuid4()),
                        role="admin",
                        secret=AUTH_SECRET,
                    )
                    other_headers = {"Authorization": f"Bearer {other_tok}"}
                    assert (await client.get(f"/documents/{doc_a}", headers=other_headers)).status_code == 404
                    assert (
                        await client.get(f"/documents/{doc_a}/pages/1", headers=other_headers)
                    ).status_code == 404
                    assert (
                        await client.post(
                            f"/documents/{doc_a}/reclassify",
                            json={"doc_type": "invoice"},
                            headers=other_headers,
                        )
                    ).status_code == 404
        finally:
            await pool.close()

        a = await admin(dsn)
        assert await scalar(a, "SELECT current_run FROM documents WHERE id = %s", (doc_a,)) == 2
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM jobs WHERE document_id = %s AND run_no = 2 AND kind = 'process'",
                (doc_a,),
            )
            == 1
        )
        await a.close()

    run_async(run())


def test_multi_tenant_roles_admin_config_per_tenant_limits_and_rls(dsn, tmp_path):
    from app.api.auth import hash_password

    async def run():
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        t_b = str(await add_tenant(a))
        doc_a = str(await add_document(a, uuid.UUID(t_a)))
        task_a = uuid.uuid4()
        await a.execute(
            """INSERT INTO review_tasks (id, tenant_id, document_id, run_no, round, level, flagged)
               VALUES (%s, %s, %s, 1, 1, 2, '[]'::jsonb)""",
            (task_a, t_a, doc_a),
        )
        admin_a_id = uuid.uuid4()
        admin_b_id = uuid.uuid4()
        await a.execute(
            """INSERT INTO users (id, tenant_id, username, password_hash, role)
               VALUES (%s, %s, 'admin_a', %s, 'admin'),
                      (%s, %s, 'admin_b', %s, 'admin')""",
            (
                admin_a_id,
                t_a,
                hash_password("PassAdminA1!"),
                admin_b_id,
                t_b,
                hash_password("PassAdminB1!"),
            ),
        )
        await a.close()

        settings = Settings(database_url=dsn, storage_root=str(tmp_path), auth_secret=AUTH_SECRET)
        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            app = create_app(settings, pool=pool, storage=LocalStorage(tmp_path))
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    # Login as Tenant A admin & Tenant B admin via DB users
                    tok_admin_a = (
                        await client.post(
                            "/auth/login",
                            json={"username": "admin_a", "password": "PassAdminA1!"},
                        )
                    ).json()["access_token"]
                    tok_admin_b = (
                        await client.post(
                            "/auth/login",
                            json={"username": "admin_b", "password": "PassAdminB1!"},
                        )
                    ).json()["access_token"]
                    h_admin_a = {"Authorization": f"Bearer {tok_admin_a}"}
                    h_admin_b = {"Authorization": f"Bearer {tok_admin_b}"}

                    # Create uploader, reviewer, approver in Tenant A via POST /admin/users
                    for uname, role in (
                        ("up_a", "uploader"),
                        ("rev_a", "reviewer"),
                        ("app_a", "approver"),
                    ):
                        cr = await client.post(
                            "/admin/users",
                            json={"username": uname, "password": "UserPass123!", "role": role},
                            headers=h_admin_a,
                        )
                        assert cr.status_code == 201

                    # Login each role
                    tokens = {}
                    for uname in ("up_a", "rev_a", "app_a"):
                        lr = await client.post(
                            "/auth/login", json={"username": uname, "password": "UserPass123!"}
                        )
                        assert lr.status_code == 200
                        tokens[uname] = {"Authorization": f"Bearer {lr.json()['access_token']}"}

                    # Wrong-role checks across endpoints
                    assert (await client.get("/review-tasks", headers=tokens["up_a"])).status_code == 403
                    assert (
                        await client.post(
                            f"/documents/{doc_a}/reclassify",
                            json={"doc_type": "contract"},
                            headers=tokens["up_a"],
                        )
                    ).status_code == 403
                    assert (
                        await client.get("/admin/tenant-config", headers=tokens["up_a"])
                    ).status_code == 403
                    assert (
                        await client.get("/admin/tenant-config", headers=tokens["rev_a"])
                    ).status_code == 403
                    assert (
                        await client.get("/admin/tenant-config", headers=tokens["app_a"])
                    ).status_code == 403
                    assert (
                        await client.post(
                            f"/review-tasks/{task_a}/decision",
                            json={"version": 1, "decision": "approve"},
                            headers=tokens["rev_a"],
                        )
                    ).status_code == 403

                    # Audited PUT /admin/tenant-config sets per-tenant limits for Tenant A
                    put_cfg = await client.put(
                        "/admin/tenant-config",
                        json={
                            "max_file_mb": 1,
                            "max_pages": 3,
                            "max_daily_documents": 1,
                            "auto_approve": False,
                            "approver_amount_threshold": "50000.00",
                        },
                        headers=h_admin_a,
                    )
                    assert put_cfg.status_code == 200
                    assert put_cfg.json()["config"]["max_file_mb"] == 1

                    # Tenant A uploader hits Tenant A's 1 MB limit (413)
                    too_big = await client.post(
                        "/documents",
                        json={"sha256": "a" * 64, "size_bytes": 2 * 1024 * 1024, "filename": "big.pdf"},
                        headers=tokens["up_a"],
                    )
                    assert too_big.status_code == 413

                    # Tenant A uploader hits Tenant A's max_daily_documents=1 limit
                    over_quota = await client.post(
                        "/documents",
                        json={"sha256": "b" * 64, "size_bytes": 100, "filename": "small.pdf"},
                        headers=tokens["up_a"],
                    )
                    assert over_quota.status_code == 429

                    # Tenant B keeps default 10 MB limit and sees only Tenant B's users
                    b_cfg = await client.get("/admin/tenant-config", headers=h_admin_b)
                    assert b_cfg.status_code == 200
                    assert b_cfg.json()["config"]["max_file_mb"] == 10
                    b_users = (await client.get("/admin/users", headers=h_admin_b)).json()
                    assert [u["username"] for u in b_users] == ["admin_b"]

                    # Cross-tenant isolation on review task
                    assert (
                        await client.get(f"/review-tasks/{task_a}", headers=h_admin_b)
                    ).status_code == 404
        finally:
            await pool.close()

        a = await admin(dsn)
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM audit_log WHERE tenant_id = %s AND action = 'config.changed'",
                (t_a,),
            )
            == 1
        )
        await a.close()

    run_async(run())
