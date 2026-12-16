"""Integration tests for transactional outbox in finalize and outbox publisher (M8.2)."""

import asyncio
import json
import uuid
from typing import Any

import psycopg
import pytest
from helpers import add_document, add_tenant, admin, run_async, scalar
from psycopg_pool import AsyncConnectionPool

from app.graph.services import GraphServices
from app.jobs.publisher import claim_outbox, publish_one
from app.storage import LocalStorage

pytestmark = pytest.mark.integration


class _FakeSink:
    def __init__(self, *, pre_existing: str | None = None, fail_exc: Exception | None = None) -> None:
        self.name = "tally"
        self.pre_existing = pre_existing
        self.fail_exc = fail_exc
        self.exists_calls: list[str] = []
        self.publish_calls: list[tuple[dict[str, Any], str]] = []

    async def exists(self, idempotency_key: str) -> str | None:
        self.exists_calls.append(idempotency_key)
        return self.pre_existing

    async def publish(self, payload: dict[str, Any], idempotency_key: str) -> str:
        self.publish_calls.append((payload, idempotency_key))
        if self.fail_exc is not None:
            raise self.fail_exc
        self.pre_existing = "VCH-101"
        return "VCH-101"


async def _seed_extraction(conn, tenant_id: str, doc_id: str, inv_no: str = "INV-101") -> str:
    ext_id = str(uuid.uuid4())
    data = {
        "document_kind": "tax_invoice",
        "supplier_name": "Demo Supplier",
        "supplier_tax_id": "1234567890123",
        "buyer_name": "Demo Buyer",
        "buyer_tax_id": None,
        "invoice_number": inv_no,
        "invoice_date": "2026-12-12",
        "due_date": None,
        "currency": "BDT",
        "subtotal": "100.00",
        "round_off": "0.00",
        "grand_total": "115.00",
        "tax_lines": [{"label": "VAT", "rate": "15", "amount": "15.00"}],
        "line_items": [],
        "bank_account": None,
        "exchange_rate": None,
    }
    await conn.execute(
        """INSERT INTO extractions
           (id, tenant_id, document_id, run_no, stage, revision,
            schema_version, prompt_version, model, data, signals, issues)
           VALUES (%s, %s, %s, 1, 'model', 0, 'inv-1.0', 'invoice-v1', 'fake',
                   %s::jsonb, '{}'::jsonb, '[]'::jsonb)""",
        (ext_id, tenant_id, doc_id, json.dumps(data)),
    )
    return ext_id


def test_finalize_writes_outbox_idempotently_and_publisher_sends_once(dsn, tmp_path):
    async def run() -> None:
        a = await admin(dsn)
        t = str(await add_tenant(a))
        d = str(await add_document(a, t))
        ext_id = await _seed_extraction(a, t, d)
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            svc = GraphServices(pool, LocalStorage(tmp_path))
            state = {"tenant_id": t, "doc_id": d, "run_no": 1, "jurisdiction": "BD-VAT"}
            assert await svc.finalize(state) is True
            assert await svc.finalize(state) is True
        finally:
            await pool.close()

        a = await admin(dsn)
        assert await scalar(a, "SELECT status FROM documents WHERE id = %s", (d,)) == "APPROVED"
        assert await scalar(a, "SELECT sync_status FROM documents WHERE id = %s", (d,)) == "PENDING"
        assert await scalar(a, "SELECT count(*) FROM outbox WHERE document_id = %s", (d,)) == 1
        idem = await scalar(a, "SELECT idempotency_key FROM outbox WHERE document_id = %s", (d,))
        assert idem == f"{t}:{d}:{ext_id}:tally"
        await a.close()

        sink = _FakeSink()
        pub = await psycopg.AsyncConnection.connect(dsn, autocommit=True)
        try:
            await pub.execute("SET ROLE docint_publisher")
            assert await publish_one(pub, {"tally": sink}) is True
            assert await publish_one(pub, {"tally": sink}) is False
        finally:
            await pub.close()

        assert len(sink.publish_calls) == 1
        assert sink.exists_calls == []

        a = await admin(dsn)
        assert await scalar(a, "SELECT status FROM outbox WHERE document_id = %s", (d,)) == "sent"
        assert await scalar(a, "SELECT external_ref FROM outbox WHERE document_id = %s", (d,)) == "VCH-101"
        assert await scalar(a, "SELECT sync_status FROM documents WHERE id = %s", (d,)) == "SYNCED"
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM audit_log WHERE document_id = %s AND action = 'outbox.sent'",
                (d,),
            )
            == 1
        )
        await a.close()

    run_async(run())


def test_outbox_reclaims_stale_lease_and_checks_exists_before_retrying(dsn):
    async def run() -> None:
        a = await admin(dsn)
        t = str(await add_tenant(a))
        d = str(await add_document(a, t))
        ext_id = await _seed_extraction(a, t, d, inv_no="INV-LEASE")
        outbox_id = str(uuid.uuid4())
        idem = f"{t}:{d}:{ext_id}:tally"
        await a.execute(
            """INSERT INTO outbox
               (id, tenant_id, document_id, extraction_id, sink, idempotency_key,
                payload, status, attempts, locked_until)
               VALUES (%s, %s, %s, %s, 'tally', %s, '{"data":{}}'::jsonb,
                       'sending', 1, now() - interval '5 seconds')""",
            (outbox_id, t, d, ext_id, idem),
        )
        await a.close()

        sink = _FakeSink(pre_existing="VCH-ALREADY-POSTED")
        pub = await psycopg.AsyncConnection.connect(dsn, autocommit=True)
        try:
            await pub.execute("SET ROLE docint_publisher")
            assert await publish_one(pub, {"tally": sink}) is True
        finally:
            await pub.close()

        assert sink.exists_calls == [idem]
        assert sink.publish_calls == []

        a = await admin(dsn)
        assert await scalar(a, "SELECT status FROM outbox WHERE id = %s", (outbox_id,)) == "sent"
        assert (
            await scalar(a, "SELECT external_ref FROM outbox WHERE id = %s", (outbox_id,))
            == "VCH-ALREADY-POSTED"
        )
        assert await scalar(a, "SELECT sync_status FROM documents WHERE id = %s", (d,)) == "SYNCED"
        await a.close()

    run_async(run())


def test_outbox_backoff_dead_and_skip_locked(dsn):
    async def run() -> None:
        a = await admin(dsn)
        t = str(await add_tenant(a))
        d1 = str(await add_document(a, t))
        d2 = str(await add_document(a, t))
        e1 = await _seed_extraction(a, t, d1, inv_no="INV-FAIL")
        e2 = await _seed_extraction(a, t, d2, inv_no="INV-LOCK")
        o1, o2 = str(uuid.uuid4()), str(uuid.uuid4())
        await a.execute(
            """INSERT INTO outbox
               (id, tenant_id, document_id, extraction_id, sink, idempotency_key, payload)
               VALUES (%s, %s, %s, %s, 'tally', %s, '{"data":{}}'::jsonb),
                      (%s, %s, %s, %s, 'tally', %s, '{"data":{}}'::jsonb)""",
            (o1, t, d1, e1, f"{t}:{d1}:{e1}:tally", o2, t, d2, e2, f"{t}:{d2}:{e2}:tally"),
        )
        await a.close()

        p1 = await psycopg.AsyncConnection.connect(dsn, autocommit=True)
        p2 = await psycopg.AsyncConnection.connect(dsn, autocommit=True)
        try:
            await p1.execute("SET ROLE docint_publisher")
            await p2.execute("SET ROLE docint_publisher")
            r1, r2 = await asyncio.gather(claim_outbox(p1), claim_outbox(p2))
            assert r1 is not None and r2 is not None
            assert {str(r1["id"]), str(r2["id"])} == {o1, o2}
        finally:
            await p1.close()
            await p2.close()

        # Reset o1 for failure/backoff/dead test and remove o2
        a = await admin(dsn)
        await a.execute("DELETE FROM outbox WHERE id = %s", (o2,))
        await a.execute(
            "UPDATE outbox SET status = 'pending', attempts = 0, locked_until = NULL WHERE id = %s",
            (o1,),
        )
        await a.close()

        failing = _FakeSink(fail_exc=ConnectionError("Tally down"))
        pub = await psycopg.AsyncConnection.connect(dsn, autocommit=True)
        try:
            await pub.execute("SET ROLE docint_publisher")
            assert await publish_one(pub, {"tally": failing}, max_attempts=2) is True

            a = await admin(dsn)
            assert await scalar(a, "SELECT status FROM outbox WHERE id = %s", (o1,)) == "failed"
            assert (
                await scalar(a, "SELECT last_error FROM outbox WHERE id = %s", (o1,))
                == "ConnectionError"
            )
            await a.execute("UPDATE outbox SET next_attempt_at = now() WHERE id = %s", (o1,))
            await a.close()

            assert await publish_one(pub, {"tally": failing}, max_attempts=2) is True
        finally:
            await pub.close()

        a = await admin(dsn)
        assert await scalar(a, "SELECT status FROM outbox WHERE id = %s", (o1,)) == "dead"
        assert await scalar(a, "SELECT sync_status FROM documents WHERE id = %s", (d1,)) == "FAILED"
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM audit_log WHERE document_id = %s AND action = 'outbox.failed'",
                (d1,),
            )
            == 2
        )
        await a.close()

    run_async(run())
