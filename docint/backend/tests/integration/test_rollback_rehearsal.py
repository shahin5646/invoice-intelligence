"""Integration test rehearsing release schema rollback and re-upgrade (M7.4)."""

import hashlib
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from helpers import add_tenant, admin, run_async, scalar
from psycopg.conninfo import conninfo_to_dict

pytestmark = pytest.mark.integration

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _run_alembic(dsn: str, *args: str) -> subprocess.CompletedProcess[str]:
    info = conninfo_to_dict(dsn)
    sa_url = (
        f"postgresql+psycopg://{info['user']}:{info['password']}"
        f"@{info['host']}:{info['port']}/{info['dbname']}"
    )
    env = {**os.environ, "DATABASE_URL": sa_url}
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_rollback_rehearsal_preserves_data_and_reupgrades(dsn):
    async def seed() -> tuple[str, str]:
        a = await admin(dsn)
        t = str(await add_tenant(a))
        doc_id = str(uuid.uuid4())
        await a.execute(
            """INSERT INTO documents (id, tenant_id, sha256, file_key, source, status)
               VALUES (%s, %s, %s, %s, 'upload', 'QUEUED')""",
            (doc_id, t, hashlib.sha256(b"rollback-doc").digest(), f"{t}/{doc_id}/doc.pdf"),
        )
        await a.close()
        return t, doc_id

    _, doc_id = run_async(seed())

    stamp = _run_alembic(dsn, "stamp", "head")
    assert stamp.returncode == 0, stamp.stderr

    cur = _run_alembic(dsn, "current")
    assert cur.returncode == 0, cur.stderr
    assert "(head)" in cur.stdout

    # Rehearse rollback from head (0006) -> 0003
    down = _run_alembic(dsn, "downgrade", "0003")
    assert down.returncode == 0, down.stderr

    cur_after_down = _run_alembic(dsn, "current")
    assert cur_after_down.returncode == 0
    assert "0003" in cur_after_down.stdout

    async def verify_after_downgrade() -> None:
        a = await admin(dsn)
        vp_reg = await scalar(a, "SELECT to_regclass('public.vendor_profiles')")
        assert vp_reg is None
        cc_reg = await scalar(a, "SELECT to_regclass('public.contract_clauses')")
        assert cc_reg is None
        rt_reg = await scalar(a, "SELECT to_regclass('public.revoked_tokens')")
        assert rt_reg is None
        status = await scalar(a, "SELECT status FROM documents WHERE id = %s", (doc_id,))
        assert status == "QUEUED"
        await a.close()

    run_async(verify_after_downgrade())

    # Roll forward again to head (0006)
    up = _run_alembic(dsn, "upgrade", "head")
    assert up.returncode == 0, up.stderr

    async def verify_after_upgrade() -> None:
        a = await admin(dsn)
        vp_reg = await scalar(a, "SELECT to_regclass('public.vendor_profiles')")
        assert vp_reg == "vendor_profiles"
        cc_reg = await scalar(a, "SELECT to_regclass('public.contract_clauses')")
        assert cc_reg == "contract_clauses"
        rt_reg = await scalar(a, "SELECT to_regclass('public.revoked_tokens')")
        assert rt_reg == "revoked_tokens"
        status = await scalar(a, "SELECT status FROM documents WHERE id = %s", (doc_id,))
        assert status == "QUEUED"
        await a.close()

    run_async(verify_after_upgrade())
