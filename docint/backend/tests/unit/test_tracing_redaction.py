"""Unit tests for masked tracing and PII/document-text redaction."""

import json
import logging

from app.observability import emit_trace_event, mask_trace_payload


def test_tracing_redaction_strips_document_text_and_secrets(caplog):
    raw = {
        "doc_id": "d-1",
        "tenant_id": "t-1",
        "run_no": 1,
        "node": "extract",
        "supplier_name": "SENSITIVE_SUPPLIER_NAME",
        "ocr_text": "SECRET_OCR_LINE",
        "grand_total": "99999.00",
        "api_key": "sk-live-secret-123",
    }
    masked = mask_trace_payload(raw)
    assert masked["doc_id"] == "d-1"
    assert masked["supplier_name"] == "[REDACTED]"
    assert masked["ocr_text"] == "[REDACTED]"
    assert masked["grand_total"] == "[REDACTED]"
    assert masked["api_key"] == "[REDACTED]"

    with caplog.at_level(logging.INFO, logger="docint.trace"):
        emit_trace_event(
            tenant_id="t-1",
            doc_id="d-1",
            run_no=1,
            node="extract",
            latency_ms=12.34,
            extra={"ocr_text": "SECRET_OCR_LINE", "model": "gpt-5.4-mini"},
        )
    assert len(caplog.records) == 1
    log_text = caplog.records[0].getMessage()
    parsed = json.loads(log_text)
    assert parsed["trace_id"] == "t-1:d-1:1"
    assert parsed["model"] == "gpt-5.4-mini"
    assert "SECRET_OCR_LINE" not in log_text
    assert "SENSITIVE_SUPPLIER_NAME" not in log_text
    assert "sk-live-secret-123" not in log_text
