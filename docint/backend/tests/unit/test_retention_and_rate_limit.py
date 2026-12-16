"""Unit tests for retention purge and free-tier rate limits / circuit breakers (P2.3)."""
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.api.rate_limit import check_global_daily_caps, check_rate_limit, reset_rate_limits
from app.retention import (
    purge_abandoned_uploads,
    purge_expired_documents,
    purge_revoked_tokens,
)
from app.storage import LocalStorage


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    async def fetchall(self):
        return self._rows

    async def fetchone(self):
        return self._rows[0] if self._rows else None


class _FakeConn:
    def __init__(self, rows_to_return):
        self.rows_to_return = rows_to_return
        self.executed: list[str] = []

    async def execute(self, sql, params=None):
        self.executed.append(sql)
        if "SELECT" in sql or "RETURNING" in sql:
            return _FakeResult(self.rows_to_return)
        return _FakeResult([])


def test_rate_limit_blocks_after_cap():
    reset_rate_limits()
    check_rate_limit("u1:127.0.0.1", max_per_minute=2, now=100.0)
    check_rate_limit("u1:127.0.0.1", max_per_minute=2, now=110.0)
    with pytest.raises(HTTPException) as exc:
        check_rate_limit("u1:127.0.0.1", max_per_minute=2, now=120.0)
    assert exc.value.status_code == 429
    # Sliding window expires after 60s
    check_rate_limit("u1:127.0.0.1", max_per_minute=2, now=161.0)


@pytest.mark.anyio
async def test_global_daily_caps_circuit_breakers():
    conn_docs = _FakeConn([{"cnt": 50}])
    with pytest.raises(HTTPException) as exc:
        await check_global_daily_caps(
            conn_docs, global_daily_doc_cap=50, daily_llm_spend_cap_usd=0.0
        )
    assert exc.value.status_code == 429

    conn_spend = _FakeConn([{"spend": 12.5}])
    with pytest.raises(HTTPException) as exc2:
        await check_global_daily_caps(
            conn_spend, global_daily_doc_cap=0, daily_llm_spend_cap_usd=10.0
        )
    assert exc2.value.status_code == 429


@pytest.mark.anyio
async def test_retention_purge_deletes_objects_and_rows(tmp_path: Path):
    storage = LocalStorage(tmp_path)
    storage.put_bytes("t1/d1/inv.pdf", b"pdf-bytes")
    storage.put_bytes("t1/d1/pages/p1.png", b"png-bytes")
    assert storage.exists("t1/d1/inv.pdf")

    conn = _FakeConn([{"id": "d1", "tenant_id": "t1", "file_key": "t1/d1/inv.pdf"}])
    n1 = await purge_abandoned_uploads(conn, storage, abandoned_hours=24)
    assert n1 == 1
    assert not storage.exists("t1/d1/inv.pdf")
    assert not storage.exists("t1/d1/pages/p1.png")
    assert any("DELETE FROM documents" in q for q in conn.executed)

    storage.put_bytes("t1/d2/inv2.pdf", b"pdf-bytes")
    conn2 = _FakeConn([{"id": "d2", "tenant_id": "t1", "file_key": "t1/d2/inv2.pdf"}])
    n2 = await purge_expired_documents(conn2, storage, retention_days=30)
    assert n2 == 1
    assert not storage.exists("t1/d2/inv2.pdf")

    conn3 = _FakeConn([("jti-expired",)])
    n3 = await purge_revoked_tokens(conn3)
    assert n3 == 1
    assert any("DELETE FROM revoked_tokens" in q for q in conn3.executed)
