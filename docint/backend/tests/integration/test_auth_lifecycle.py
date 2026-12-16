"""Integration tests for self-serve auth lifecycle, JWT revocation, and retention purge."""

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from helpers import add_tenant, admin, run_async, scalar
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg_pool import AsyncConnectionPool

from app.api.main import create_app
from app.core.config import Settings
from app.retention import run_retention_purge
from app.storage import LocalStorage

pytestmark = [pytest.mark.integration, pytest.mark.security]

AUTH_SECRET = "lifecycle-test-secret"


def test_signup_verify_logout_revocation_and_password_reset(dsn, tmp_path):
    async def run() -> None:
        settings = Settings(
            database_url=dsn,
            storage_root=str(tmp_path),
            auth_secret=AUTH_SECRET,
            environment="development",
        )
        storage = LocalStorage(tmp_path)
        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            app = create_app(settings, pool=pool, storage=storage)
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    # 1. Signup creates tenant + admin user + returns token & verification token
                    signup_resp = await client.post(
                        "/auth/signup",
                        json={
                            "username": "alice",
                            "email": "Alice@Example.com",
                            "password": "StrongPassword123!",
                            "organization_name": "Acme Corp",
                        },
                    )
                    assert signup_resp.status_code == 201, signup_resp.text
                    signup_body = signup_resp.json()
                    assert signup_body["role"] == "admin"
                    assert signup_body["email_verified"] is False
                    assert signup_body["verification_token"]
                    token = signup_body["access_token"]
                    headers = {"Authorization": f"Bearer {token}"}

                    # 2. Duplicate username or email returns 409
                    dup_resp = await client.post(
                        "/auth/signup",
                        json={
                            "username": "alice",
                            "email": "other@example.com",
                            "password": "StrongPassword123!",
                            "organization_name": "Other Corp",
                        },
                    )
                    assert dup_resp.status_code == 409

                    # 3. Verify email works and invalid token fails
                    bad_verify = await client.post("/auth/verify-email", json={"token": "bad-token"})
                    assert bad_verify.status_code == 400
                    good_verify = await client.post(
                        "/auth/verify-email", json={"token": signup_body["verification_token"]}
                    )
                    assert good_verify.status_code == 200
                    assert good_verify.json() == {"verified": True}

                    # 4. Authenticated request succeeds before logout
                    before_logout = await client.get("/admin/tenant-config", headers=headers)
                    assert before_logout.status_code == 200
                    assert before_logout.json()["name"] == "Acme Corp"

                    # 5. Logout revokes token; subsequent request with same token returns 401
                    logout_resp = await client.post("/auth/logout", headers=headers)
                    assert logout_resp.status_code == 200
                    assert logout_resp.json() == {"revoked": True}

                    after_logout = await client.get("/admin/tenant-config", headers=headers)
                    assert after_logout.status_code == 401
                    assert "revoked" in after_logout.json()["detail"].lower()

                    # 6. Password reset request & confirm updates password
                    reset_req = await client.post(
                        "/auth/password-reset/request", json={"email": "alice@example.com"}
                    )
                    assert reset_req.status_code == 200
                    reset_token = reset_req.json()["reset_token"]
                    assert reset_token

                    reset_conf = await client.post(
                        "/auth/password-reset/confirm",
                        json={"token": reset_token, "new_password": "NewStrongPassword456!"},
                    )
                    assert reset_conf.status_code == 200
                    assert reset_conf.json() == {"reset": True}

                    # Old password rejected, new password accepted
                    old_login = await client.post(
                        "/auth/login",
                        json={"username": "alice", "password": "StrongPassword123!"},
                    )
                    assert old_login.status_code == 401

                    new_login = await client.post(
                        "/auth/login",
                        json={"username": "alice", "password": "NewStrongPassword456!"},
                    )
                    assert new_login.status_code == 200
                    assert new_login.json()["tenant_id"] == signup_body["tenant_id"]
        finally:
            await pool.close()

    run_async(run())


def test_retention_purge_deletes_expired_docs_and_revoked_tokens(dsn, tmp_path):
    async def run() -> None:
        storage = LocalStorage(tmp_path)
        async with AsyncPostgresSaver.from_conn_string(dsn) as cp:
            await cp.setup()
        a = await admin(dsn)
        t_id = str(await add_tenant(a))

        abandoned_id = str(uuid.uuid4())
        expired_id = str(uuid.uuid4())
        fresh_id = str(uuid.uuid4())
        abandoned_key = f"{t_id}/{abandoned_id}/abandoned.pdf"
        expired_key = f"{t_id}/{expired_id}/expired.pdf"
        fresh_key = f"{t_id}/{fresh_id}/fresh.pdf"
        storage.put_bytes(abandoned_key, b"abandoned")
        storage.put_bytes(expired_key, b"expired")
        storage.put_bytes(fresh_key, b"fresh")

        old_abandoned = datetime.now(tz=timezone.utc) - timedelta(hours=48)
        old_expired = datetime.now(tz=timezone.utc) - timedelta(days=45)
        now = datetime.now(tz=timezone.utc)

        await a.execute(
            """INSERT INTO documents (id, tenant_id, sha256, file_key, source, status, created_at)
               VALUES (%s, %s, %s, %s, 'upload', 'AWAITING_UPLOAD', %s),
                      (%s, %s, %s, %s, 'upload', 'APPROVED', %s),
                      (%s, %s, %s, %s, 'upload', 'APPROVED', %s)""",
            (
                abandoned_id,
                t_id,
                hashlib.sha256(b"a").digest(),
                abandoned_key,
                old_abandoned,
                expired_id,
                t_id,
                hashlib.sha256(b"e").digest(),
                expired_key,
                old_expired,
                fresh_id,
                t_id,
                hashlib.sha256(b"f").digest(),
                fresh_key,
                now,
            ),
        )
        await a.execute(
            """INSERT INTO revoked_tokens (jti, expires_at)
               VALUES ('expired-jti', %s), ('active-jti', %s)""",
            (now - timedelta(hours=1), now + timedelta(hours=1)),
        )
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            counts = await run_retention_purge(pool, storage, retention_days=30, abandoned_hours=24)
            assert counts["abandoned_purged"] == 1
            assert counts["expired_purged"] == 1
            assert counts["revoked_tokens_purged"] == 1
        finally:
            await pool.close()

        assert not storage.exists(abandoned_key)
        assert not storage.exists(expired_key)
        assert storage.exists(fresh_key)

        a = await admin(dsn)
        assert await scalar(a, "SELECT count(*) FROM documents WHERE id = %s", (fresh_id,)) == 1
        assert await scalar(a, "SELECT count(*) FROM documents WHERE id = %s", (abandoned_id,)) == 0
        assert await scalar(a, "SELECT count(*) FROM revoked_tokens WHERE jti = 'active-jti'") == 1
        assert await scalar(a, "SELECT count(*) FROM revoked_tokens WHERE jti = 'expired-jti'") == 0
        await a.close()

    run_async(run())
