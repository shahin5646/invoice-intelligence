"""Unit tests for the remote-LLM data-egress guard (Q4)."""

from pathlib import Path

import pytest

from app.core.config import Settings, load
from app.extraction.egress import (
    RemoteEgressBlockedError,
    check_remote_egress_allowed,
    is_remote_llm_endpoint,
)

DOCINT_ROOT = Path(__file__).resolve().parents[3]


def test_allow_remote_llm_on_real_data_defaults_to_false(monkeypatch):
    assert Settings(database_url="postgresql://localhost/docint").allow_remote_llm_on_real_data is False

    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/docint")
    monkeypatch.delenv("ALLOW_REMOTE_LLM_ON_REAL_DATA", raising=False)
    assert load().allow_remote_llm_on_real_data is False

    monkeypatch.setenv("ALLOW_REMOTE_LLM_ON_REAL_DATA", "true")
    assert load().allow_remote_llm_on_real_data is True


def test_is_remote_llm_endpoint_distinguishes_fake_local_and_remote(monkeypatch):
    monkeypatch.delenv("LLM_ALLOWED_HOSTS", raising=False)
    assert is_remote_llm_endpoint("fake", "https://api.example.com/v1") is False
    assert is_remote_llm_endpoint("openai", "http://localhost:11434/v1") is False
    assert is_remote_llm_endpoint("openai", "http://127.0.0.1:8080/v1") is False
    assert is_remote_llm_endpoint("openai", "http://[::1]:8080/v1") is False
    assert is_remote_llm_endpoint("openai", "") is True
    assert is_remote_llm_endpoint("openai", "https://api.inmetech.com/v1") is True
    assert is_remote_llm_endpoint("anthropic", "https://api.anthropic.com/v1") is True
    assert is_remote_llm_endpoint("ollama", "https://remote.example.com/v1") is True
    assert is_remote_llm_endpoint("openai", "http://ollama:11434/v1") is True

    monkeypatch.setenv("LLM_ALLOWED_HOSTS", "ollama, vllm-internal")
    assert is_remote_llm_endpoint("openai", "http://ollama:11434/v1") is False
    assert is_remote_llm_endpoint("openai", "http://vllm-internal:8000/v1") is False
    assert is_remote_llm_endpoint("openai", "https://api.inmetech.com/v1") is True


def test_remote_egress_allows_synthetic_sample_even_when_flag_false():
    s05_bytes = (DOCINT_ROOT / "data" / "samples" / "S05.pdf").read_bytes()
    check_remote_egress_allowed(
        s05_bytes,
        remote_llm_egress=True,
        allow_remote_llm_on_real_data=False,
    )


def test_remote_egress_blocks_real_doc_when_false_and_allows_when_true():
    real_pdf_bytes = b"%PDF-1.4\n% real vendor invoice bytes not from make_samples.py\n%%EOF\n"
    with pytest.raises(RemoteEgressBlockedError, match=r"remote model not approved for real data \(Q4\)"):
        check_remote_egress_allowed(
            real_pdf_bytes,
            remote_llm_egress=True,
            allow_remote_llm_on_real_data=False,
        )

    # Setting ALLOW_REMOTE_LLM_ON_REAL_DATA=true allows it
    assert (
        check_remote_egress_allowed(
            real_pdf_bytes,
            remote_llm_egress=True,
            allow_remote_llm_on_real_data=True,
        )
        is True
    )


def test_remote_egress_fails_closed_when_hashes_or_bytes_unavailable(monkeypatch):
    import app.extraction.egress as egress_mod

    s05_bytes = (DOCINT_ROOT / "data" / "samples" / "S05.pdf").read_bytes()

    def _boom():
        raise egress_mod.RemoteEgressBlockedError(
            "remote model not approved for real data (Q4): cannot build synthetic hash list"
        )

    monkeypatch.setattr(egress_mod, "synthetic_sample_sha256s", _boom)
    with pytest.raises(RemoteEgressBlockedError, match="Q4"):
        check_remote_egress_allowed(
            s05_bytes,
            remote_llm_egress=True,
            allow_remote_llm_on_real_data=False,
        )

    with pytest.raises(RemoteEgressBlockedError, match="Q4"):
        check_remote_egress_allowed(
            b"",
            remote_llm_egress=True,
            allow_remote_llm_on_real_data=False,
        )


def test_eval_script_refuses_inbox_and_private_without_flag(monkeypatch, capsys):
    from app.extraction.egress import require_remote_eval_approval

    monkeypatch.setenv("ALLOW_REMOTE_LLM_ON_REAL_DATA", "false")
    monkeypatch.setenv("LLM_ALLOWED_HOSTS", "")
    with pytest.raises(RemoteEgressBlockedError, match="Q4"):
        require_remote_eval_approval(
            [DOCINT_ROOT / "data" / "inbox", DOCINT_ROOT / "backend" / "evals" / "private" / "dev_v0.jsonl"],
            llm_provider="openai",
            base_url="https://api.inmetech.com/v1",
        )
    err = capsys.readouterr().err
    assert "ALLOW_REMOTE_LLM_ON_REAL_DATA=true" in err

    monkeypatch.setenv("ALLOW_REMOTE_LLM_ON_REAL_DATA", "true")
    require_remote_eval_approval(
        [DOCINT_ROOT / "data" / "inbox"],
        llm_provider="openai",
        base_url="https://api.inmetech.com/v1",
    )


def test_egress_writes_audit_event_without_content_when_approved(tmp_path):
    import asyncio
    import json
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from app.extraction.schema_llm import FieldRef, InvoiceRaw
    from app.graph.services import GraphServices
    from app.reading.types import OcrDoc, OcrLine
    from app.storage import LocalStorage

    recorded_audits: list[dict] = []

    class _FakeCursor:
        async def fetchone(self):
            return {"id": "ext-1", "config": {}}

    class _FakeConn:
        row_factory = None

        async def execute(self, sql, params=None):
            if "INSERT INTO audit_log" in sql:
                recorded_audits.append({"sql": sql, "params": params})
            return _FakeCursor()

    class _FakePool:
        @asynccontextmanager
        async def connection(self):
            yield _FakeConn()

    class _FakeStructured:
        async def ainvoke(self, _msgs):
            kwargs = {f: FieldRef() for f in InvoiceRaw.model_fields if f not in ("line_items", "tax_lines")}
            kwargs["currency"] = FieldRef(value="BDT", evidence=["p1.1"])
            return {"parsed": InvoiceRaw(**kwargs, line_items=[], tax_lines=[]), "parsing_error": None}

    class _FakeModel:
        def with_structured_output(self, *_args, **_kwargs):
            return _FakeStructured()

    storage = LocalStorage(tmp_path)
    storage.put_bytes("t1/d1/real.pdf", b"%PDF-1.4\nSECRET_INVOICE_CONTENT\n", "application/pdf")
    ocr = OcrDoc(
        page_count=1,
        source="text_layer",
        lines=[
            OcrLine(
                page=1,
                line_id="p1.1",
                text="BDT SECRET_INVOICE_CONTENT",
                bbox=(0, 0, 1, 1),
                conf=0.99,
                source="text_layer",
            )
        ],
    )
    storage.put_bytes(
        "t1/d1/ocr.json",
        json.dumps({
            "page_count": 1,
            "source": "text_layer",
            "lines": [
                {
                    "page": 1,
                    "line_id": "p1.1",
                    "text": ln.text,
                    "bbox": list(ln.bbox),
                    "conf": ln.conf,
                    "source": ln.source,
                }
                for ln in ocr.lines
            ],
        }).encode(),
        "application/json",
    )

    svc = GraphServices(
        _FakePool(),
        storage,
        _FakeModel(),
        model_name="gpt-5.4-mini-2026-03-17",
        remote_llm_egress=True,
        allow_remote_llm_on_real_data=True,
        llm_host="api.inmetech.com",
    )
    svc._tenant_tx = lambda _tid: _FakePool().connection()  # type: ignore[method-assign]
    svc._fetch_vendor_memory = AsyncMock(return_value=[])  # type: ignore[attr-defined]

    asyncio.run(
        svc.extract({
            "tenant_id": "t1",
            "doc_id": "d1",
            "run_no": 1,
            "file_key": "t1/d1/real.pdf",
            "ocr_key": "t1/d1/ocr.json",
        })
    )
    egress_events = [a for a in recorded_audits if a["params"][3] == "egress.real_data_sent"]
    assert len(egress_events) == 1
    payload_str = egress_events[0]["params"][5]
    assert "api.inmetech.com" in payload_str
    assert "d1" in payload_str
    assert "SECRET_INVOICE_CONTENT" not in payload_str


def test_tally_sink_allows_listed_lan_host_and_blocks_unlisted(monkeypatch):
    import asyncio

    import app.sinks.tally as tally_mod
    from app.sinks.tally import TallyExportSink

    called: list[str] = []

    def _fake_post(url: str, _xml: str, _timeout: float) -> str:
        called.append(url)
        return "<RESPONSE><CREATED>1</CREATED></RESPONSE>"

    monkeypatch.setattr(tally_mod, "_post_xml_sync", _fake_post)
    monkeypatch.setenv("ALLOW_REMOTE_LLM_ON_REAL_DATA", "true")
    monkeypatch.setenv("TALLY_ALLOWED_HOSTS", "192.168.1.50, tally-lan")

    unlisted = TallyExportSink(url="http://192.168.1.99:9000")
    with pytest.raises(
        RemoteEgressBlockedError,
        match=r"remote Tally endpoint not approved for real data \(Q4\)",
    ):
        asyncio.run(unlisted._post("<ENVELOPE/>"))
    assert called == []

    local_sink = TallyExportSink(url="http://127.0.0.1:9000")
    asyncio.run(local_sink._post("<ENVELOPE/>"))
    assert called == ["http://127.0.0.1:9000"]

    listed_lan = TallyExportSink(url="http://192.168.1.50:9000")
    asyncio.run(listed_lan._post("<ENVELOPE/>"))
    assert called == ["http://127.0.0.1:9000", "http://192.168.1.50:9000"]


def test_network_guard_blocks_non_local_host():
    import socket

    with pytest.raises(RuntimeError, match="without @pytest.mark.injection"):
        socket.create_connection(("api.inmetech.com", 443), timeout=1)
