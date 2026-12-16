import asyncio
import os
import time
from pathlib import Path

import pytest

from app.reading.preprocess import FileRejectedError
from app.reading.sandbox import (
    SandboxError,
    SandboxLimits,
    prepare_document_sandboxed,
    read_document_sandboxed,
    run_sandboxed_call,
)

SAMPLES_DIR = Path(__file__).resolve().parents[3] / "data" / "samples"


def _hang_forever() -> dict:
    time.sleep(30)
    return {"done": True}


def _crash_process() -> dict:
    os._exit(2)


def _inspect_env() -> dict:
    return {
        "has_openai_key": "OPENAI_API_KEY" in os.environ,
        "has_database_url": "DATABASE_URL" in os.environ,
        "no_proxy": os.environ.get("NO_PROXY"),
    }


def test_sandbox_reads_valid_pdf_and_isolates_env(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret-key")
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")

    async def run():
        env_info = await run_sandboxed_call(
            "tests.unit.test_reading_sandbox:_inspect_env", [], limits=SandboxLimits(timeout_s=5.0)
        )
        assert env_info == {"has_openai_key": False, "has_database_url": False, "no_proxy": "*"}

        doc = await read_document_sandboxed(
            SAMPLES_DIR / "S01.pdf", sandbox_limits=SandboxLimits(timeout_s=15.0)
        )
        assert doc.source == "text_layer"
        assert len(doc.lines) >= 10

    asyncio.run(run())


def test_sandbox_kills_hanging_file_and_worker_survives():
    async def run():
        with pytest.raises(SandboxError) as exc:
            await run_sandboxed_call(
                "tests.unit.test_reading_sandbox:_hang_forever", [], limits=SandboxLimits(timeout_s=0.3)
            )
        assert exc.value.code == "timeout"

        # Worker survives and can process the next valid document cleanly.
        doc = await read_document_sandboxed(
            SAMPLES_DIR / "S01.pdf", sandbox_limits=SandboxLimits(timeout_s=15.0)
        )
        assert doc.has_usable_text()

    asyncio.run(run())


def test_sandbox_handles_crashing_and_rejected_files(tmp_path):
    bad_pdf = tmp_path / "corrupt.pdf"
    bad_pdf.write_bytes(b"%PDF-1.4\nbroken")

    async def run():
        with pytest.raises(SandboxError) as exc:
            await run_sandboxed_call(
                "tests.unit.test_reading_sandbox:_crash_process", [], limits=SandboxLimits(timeout_s=5.0)
            )
        assert exc.value.code == "crash"

        with pytest.raises(FileRejectedError) as exc2:
            await read_document_sandboxed(bad_pdf, sandbox_limits=SandboxLimits(timeout_s=15.0))
        assert exc2.value.code == "corrupt"

    asyncio.run(run())


def test_prepare_document_sandboxed_separates_digital_and_scanned_pdfs(tmp_path):
    import pypdfium2 as pdfium

    # Create a scanned (image-only) PDF from S05.pdf
    pdf = pdfium.PdfDocument(str(SAMPLES_DIR / "S05.pdf"))
    try:
        pil_img = pdf[0].render(scale=1.5).to_pil().convert("RGB")
    finally:
        pdf.close()
    scan_pdf = tmp_path / "scanned.pdf"
    pil_img.save(scan_pdf, format="PDF", resolution=108.0)

    async def run():
        dig_dir = tmp_path / "dig_work"
        prep_dig = await prepare_document_sandboxed(
            SAMPLES_DIR / "S01.pdf", dig_dir, sandbox_limits=SandboxLimits(timeout_s=20.0)
        )
        assert prep_dig.ocr is not None
        assert prep_dig.ocr.source == "text_layer"
        assert prep_dig.ocr_paths == ()
        assert len(prep_dig.preview_paths) == 1 and prep_dig.preview_paths[0].is_file()

        scan_dir = tmp_path / "scan_work"
        prep_scan = await prepare_document_sandboxed(
            scan_pdf, scan_dir, sandbox_limits=SandboxLimits(timeout_s=20.0)
        )
        assert prep_scan.ocr is None
        assert len(prep_scan.preview_paths) == 1 and prep_scan.preview_paths[0].is_file()
        assert len(prep_scan.ocr_paths) == 1 and prep_scan.ocr_paths[0].is_file()

    asyncio.run(run())


def test_graph_services_does_not_import_pdf_or_pil_parsers():
    import inspect

    import app.graph.services as svc_mod

    src = inspect.getsource(svc_mod)
    assert "pypdfium2" not in src
    assert "PIL" not in src
