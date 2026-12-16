"""Unit tests for token jti (P3.1), ClamdAntivirusScanner (P3.2), and metrics/alerts (P3.3/P4.1)."""
import socketserver
import threading

import pytest
from fastapi import HTTPException

from app.antivirus import EICAR_SIGNATURE, ClamdAntivirusScanner
from app.api.auth import sign_token, verify_token
from app.extraction.egress import RemoteEgressBlockedError
from app.observability import (
    emit_trace_event,
    get_stage_metrics_summary,
    reset_stage_metrics,
    send_alert_webhook,
)


def test_token_includes_jti_and_exp():
    tok = sign_token(
        tenant_id="00000000-0000-0000-0000-000000000001",
        user_id="00000000-0000-0000-0000-000000000002",
        role="admin",
        secret="test-secret",
        ttl_s=60,
        now=1000,
    )
    ctx = verify_token(tok, "test-secret", now=1010)
    assert ctx.jti
    assert ctx.exp == 1060
    with pytest.raises(HTTPException) as exc:
        verify_token(tok, "test-secret", now=1060)
    assert exc.value.status_code == 401


class _MockClamdHandler(socketserver.BaseRequestHandler):
    def handle(self):
        cmd = self.request.recv(10)
        assert cmd == b"zINSTREAM\0"
        payload = bytearray()
        while True:
            hdr = self.request.recv(4)
            if not hdr or len(hdr) < 4:
                break
            length = int.from_bytes(hdr, "big")
            if length == 0:
                break
            chunk = b""
            while len(chunk) < length:
                chunk += self.request.recv(length - len(chunk))
            payload.extend(chunk)
        if EICAR_SIGNATURE in bytes(payload):
            self.request.sendall(b"stream: Eicar-Signature FOUND\0")
        else:
            self.request.sendall(b"stream: OK\0")


def test_clamd_scanner_tcp_instream():
    with socketserver.TCPServer(("127.0.0.1", 0), _MockClamdHandler) as srv:
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            scanner = ClamdAntivirusScanner(host="127.0.0.1", port=port)
            clean_ok, sig_ok = scanner.scan(b"hello clean invoice pdf")
            assert clean_ok is True
            assert sig_ok is None

            clean_bad, sig_bad = scanner.scan(b"prefix-" + EICAR_SIGNATURE + b"-suffix")
            assert clean_bad is False
            assert sig_bad == "Eicar-Signature"
        finally:
            srv.shutdown()


def test_stage_metrics_and_alert_egress_guard():
    reset_stage_metrics()
    emit_trace_event(
        tenant_id="t1",
        doc_id="d1",
        run_no=1,
        node="extract",
        latency_ms=120.5,
        extra={"input_tokens": 500, "output_tokens": 200},
    )
    emit_trace_event(
        tenant_id="t1",
        doc_id="d2",
        run_no=1,
        node="extract",
        latency_ms=80.5,
        extra={"input_tokens": 300, "output_tokens": 100},
    )
    summary = get_stage_metrics_summary()
    assert summary["extract"]["count"] == 2
    assert summary["extract"]["avg_ms"] == 100.5
    assert summary["extract"]["max_ms"] == 120.5
    assert summary["extract"]["input_tokens"] == 800
    assert summary["extract"]["output_tokens"] == 300

    with pytest.raises(RemoteEgressBlockedError):
        send_alert_webhook("https://unapproved.example.com/hook", {"status": "QUARANTINED"})


@pytest.mark.anyio
async def test_worker_dlq_triggers_alert_webhook(monkeypatch):
    from contextlib import asynccontextmanager

    from app.jobs import worker as worker_mod

    job = {
        "id": 7,
        "tenant_id": "t1",
        "document_id": "d1",
        "run_no": 1,
        "attempts": 3,
        "max_attempts": 3,
    }

    async def fake_claim(_conn):
        return job

    async def fake_run_job(_graph, _job, _doc):
        raise RuntimeError("boom")

    finish_calls: list[tuple] = []

    async def fake_finish(_conn, j, error=None):
        finish_calls.append((j["id"], error))

    alerts: list[tuple[str, dict]] = []

    def fake_send_alert(url, payload, **_kw):
        alerts.append((url, payload))
        return True

    class _Cur:
        async def execute(self, *_a):
            return None

        async def fetchone(self):
            return {"file_key": "k", "status": "QUEUED", "current_run": 1}

    class _Conn:
        @asynccontextmanager
        async def transaction(self):
            yield

        def cursor(self, **_kw):
            return _Cur()

        async def execute(self, *_a):
            return None

    monkeypatch.setattr(worker_mod, "claim", fake_claim)
    monkeypatch.setattr(worker_mod, "run_job", fake_run_job)
    monkeypatch.setattr(worker_mod, "finish", fake_finish)
    monkeypatch.setattr(worker_mod, "send_alert_webhook", fake_send_alert)

    did = await worker_mod.work_one(
        _Conn(),
        object(),
        alert_webhook_url="https://alerts.example.com/hook",
        alert_allowed_hosts=("alerts.example.com",),
    )
    assert did is True
    assert finish_calls == [(7, "RuntimeError")]
    assert len(alerts) == 1
    assert alerts[0][1]["status"] == "DEAD_LETTER"
    assert alerts[0][1]["error_class"] == "RuntimeError"
