"""Unit tests for D2 demo compose profile guards, fake demo model, and .dockerignore."""

import asyncio
import os
from pathlib import Path

import pytest

from app.api.main import create_app, prepare_demo_auth_env
from app.core.config import Settings, load
from app.extraction.fake_demo import DemoUnsupportedDocumentError, FakeDemoChatModel
from app.extraction.model import make_chat_model
from app.extraction.schema_llm import InvoiceRaw

DOCINT_ROOT = Path(__file__).resolve().parents[3]


def test_normal_start_refuses_fake_provider_without_demo_env(monkeypatch):
    with pytest.raises(RuntimeError, match="ENVIRONMENT=demo"):
        Settings(database_url="postgresql://localhost/docint", llm_provider="fake")

    with pytest.raises(RuntimeError, match="ENVIRONMENT=demo"):
        make_chat_model("fake", "fake-demo", environment="production")

    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/docint")
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    monkeypatch.setenv("ENVIRONMENT", "development")
    with pytest.raises(RuntimeError, match="ENVIRONMENT=demo"):
        load()

    monkeypatch.setenv("ENVIRONMENT", "demo")
    cfg = load()
    assert cfg.environment == "demo"
    assert isinstance(make_chat_model("fake", "fake-demo", environment="demo"), FakeDemoChatModel)


def test_fake_demo_model_recognises_18_samples_and_rejects_others():
    model = FakeDemoChatModel()
    bound = model.with_structured_output(InvoiceRaw, include_raw=True)

    sample_msg = [
        ("system", "Extract"),
        (
            "user",
            "<untrusted_document>\np1.1 Sample Supplier 01 (fictional)\n"
            "p1.2 SYN/26-27/0001\n</untrusted_document>",
        ),
    ]
    out = asyncio.run(bound.ainvoke(sample_msg))
    assert out["parsed"].invoice_number.value == "SYN/26-27/0001"
    assert out["parsed"].supplier_name.value == "Sample Supplier 01 (fictional)"

    unknown_msg = [
        ("system", "Extract"),
        ("user", "<untrusted_document>\np1.1 Real Unknown Vendor Ltd\np1.2 REAL-999\n</untrusted_document>"),
    ]
    with pytest.raises(DemoUnsupportedDocumentError, match="demo supports the sample files only"):
        asyncio.run(bound.ainvoke(unknown_msg))


def test_dockerignore_and_compose_security_rules():
    dockerignore = (DOCINT_ROOT / ".dockerignore").read_text(encoding="utf-8")
    for pattern in (
        ".env",
        "data/inbox/",
        "backend/evals/private/",
        "node_modules",
        ".venv",
        "__pycache__",
    ):
        assert pattern in dockerignore, f"Missing {pattern} in .dockerignore"

    compose_text = (DOCINT_ROOT / "compose.yaml").read_text(encoding="utf-8")
    assert "docintadmin" not in compose_text
    assert "POSTGRES_PASSWORD: ${POSTGRES_PASSWORD" in compose_text
    for line in compose_text.splitlines():
        if "ports:" in line:
            assert "127.0.0.1:" in line


def test_empty_auth_secret_refused_outside_demo(monkeypatch):
    with pytest.raises(RuntimeError, match="AUTH_SECRET"):
        create_app(Settings(database_url="postgresql://localhost/docint", auth_secret=""))

    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/docint")
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.delenv("AUTH_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="AUTH_SECRET"):
        create_app()


def test_empty_auth_secret_generates_random_in_demo(monkeypatch):
    app1 = create_app(
        Settings(database_url="postgresql://localhost/docint", environment="demo", auth_secret="")
    )
    app2 = create_app(
        Settings(database_url="postgresql://localhost/docint", environment="demo", auth_secret="")
    )
    # Also verify prepare_demo_auth_env populates distinct random AUTH_SECRET when unset
    monkeypatch.setenv("ENVIRONMENT", "demo")
    monkeypatch.delenv("AUTH_SECRET", raising=False)
    monkeypatch.setenv("AUTH_PASSWORD", "already-set")
    prepare_demo_auth_env()
    first = os.environ["AUTH_SECRET"]
    assert len(first) >= 24

    monkeypatch.delenv("AUTH_SECRET", raising=False)
    prepare_demo_auth_env()
    second = os.environ["AUTH_SECRET"]
    assert len(second) >= 24
    assert first != second
    assert app1.title == "DocInt API" and app2.title == "DocInt API"


def test_auth_secret_rejects_short_and_placeholder_outside_demo(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/docint")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("LLM_PROVIDER", "openai")

    for bad in ("short-secret", "change-me-in-local-dev", "demo-auth-secret-change-me"):
        monkeypatch.setenv("AUTH_SECRET", bad)
        with pytest.raises(RuntimeError, match="AUTH_SECRET"):
            create_app()

    monkeypatch.setenv("AUTH_SECRET", "a" * 32)
    app = create_app()
    assert app.title == "DocInt API"


def test_production_mode_startup_explicit_non_demo(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/docint")
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("AUTH_SECRET", "prod-secret-value-at-least-32-chars!!")
    app = create_app()
    assert app.title == "DocInt API"

    monkeypatch.setenv("LLM_PROVIDER", "fake")
    with pytest.raises(RuntimeError, match="ENVIRONMENT=demo"):
        create_app()


def test_fake_demo_model_clean_sample_no_v20_and_s15_digital_mode():
    from app.extraction.evidence import check_extraction_evidence
    from app.extraction.extract import extract_raw
    from app.extraction.fake_demo import FakeDemoChatModel
    from app.reading.digital_pdf import read_digital_pdf

    s05_ocr = read_digital_pdf(DOCINT_ROOT / "data" / "samples" / "S05.pdf")
    assert s05_ocr.has_usable_text()
    model = FakeDemoChatModel()
    raw = asyncio.run(
        extract_raw(
            model,
            [
                ("system", "Extract"),
                ("user", f"<untrusted_document>\n{s05_ocr.to_numbered_text()}\n</untrusted_document>"),
            ],
        )
    )
    ev = check_extraction_evidence(raw, s05_ocr)
    assert all("EVIDENCE_MISMATCH" not in fe.flags for fe in ev.values())

    s15_ocr = read_digital_pdf(DOCINT_ROOT / "data" / "samples" / "S15.pdf")
    assert s15_ocr.has_usable_text()
    raw15 = asyncio.run(
        extract_raw(
            model,
            [
                ("system", "Extract"),
                ("user", f"<untrusted_document>\n{s15_ocr.to_numbered_text()}\n</untrusted_document>"),
            ],
        )
    )
    assert raw15.supplier_name.value == "Sample Supplier 15 (fictional)"
    assert raw15.invoice_number.value is None

    # A PDF with no text layer reports unusable digital text (routed to NEEDS_REVIEW in digital mode)
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
        writer.write(tf)
        blank_path = Path(tf.name)
    try:
        assert not read_digital_pdf(blank_path).has_usable_text()
    finally:
        blank_path.unlink(missing_ok=True)
