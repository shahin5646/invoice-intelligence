import asyncio

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from scenarios import ALL


@pytest.mark.parametrize("scenario", ALL, ids=lambda f: f.__name__)
def test_graph(scenario):
    asyncio.run(scenario(InMemorySaver()))


@pytest.mark.parametrize("status_code, expected", [
    (408, True),
    (429, True),
    (500, True),
    (502, True),
    (503, True),
    (400, False),
    (401, False),
    (404, False),
    (422, False),
    (None, False),
])
def test_is_transient_http_status_codes(status_code, expected):
    from app.graph.builder import is_transient

    class HttpErr(Exception):
        def __init__(self, code):
            self.status_code = code

    assert is_transient(HttpErr(status_code)) is expected


def test_is_transient_treats_sandbox_timeout_as_transient():
    from app.graph.builder import is_transient
    from app.reading.sandbox import SandboxError

    assert is_transient(SandboxError("timeout", "process killed after 180.0s")) is True
    assert is_transient(SandboxError("crash", "sandboxed process exited with code 3221225786: ")) is True
    assert is_transient(SandboxError("crash", "sandboxed process exited with code 1: segfault")) is False
    assert is_transient(SandboxError("nonzero", "worker exited 1")) is False


def test_read_timeout_starts_after_ocr_semaphore_acquired(tmp_path, monkeypatch):
    import threading
    import time
    from pathlib import Path
    from unittest.mock import MagicMock

    import app.graph.services as svc_mod
    from app.graph.services import GraphServices
    from app.reading import ocr as ocr_mod
    from app.reading.sandbox import PreparedDocument
    from app.reading.types import OcrDoc, OcrLine

    class _MemStorage:
        def get_bytes(self, _key: str) -> bytes:
            return b"%PDF-1.4 fake"

        def put_bytes(self, _key: str, _data: bytes, _ctype: str) -> None:
            return None

    svc = GraphServices(MagicMock(), _MemStorage(), ocr_mode="auto", read_timeout_s=0.15)
    calls = 0
    lock = threading.Lock()

    async def fake_prepare(path: Path, work_dir: Path, *_a, **_kw) -> PreparedDocument:
        ocr_img = work_dir / "ocr_p1.png"
        ocr_img.write_bytes(b"png")
        return PreparedDocument(page_count=1, ocr=None, ocr_paths=(ocr_img,))

    def slow_then_fast(ocr_paths: list[Path], _limits=None, *, lang=None):
        nonlocal calls
        with lock:
            calls += 1
            n = calls
        time.sleep(0.25 if n == 1 else 0.02)
        return OcrDoc(
            page_count=1,
            source="paddleocr",
            lines=[
                OcrLine(
                    page=1,
                    line_id="p1.1",
                    text="INV-1",
                    bbox=(0.1, 0.1, 0.5, 0.2),
                    conf=0.9,
                    source="paddleocr",
                )
            ],
        )

    monkeypatch.setattr(svc_mod, "prepare_document_sandboxed", fake_prepare)
    monkeypatch.setattr(ocr_mod, "read_prepared_images", slow_then_fast)

    async def _run():
        # Slot 1 holds _ocr_sem for 0.25s (> read_timeout_s=0.15s) so it times out cleanly;
        # Slot 2 waits 0.25s for _ocr_sem, then runs 0.02s and MUST succeed.
        svc._ocr_sem = asyncio.Semaphore(1)
        svc.read_timeout_s = 0.15

        async def first():
            return await svc.read({"tenant_id": "t", "doc_id": "d1", "run_no": 1, "file_key": "t/d1/a.pdf"})

        async def second():
            await asyncio.sleep(0.02)
            return await svc.read({"tenant_id": "t", "doc_id": "d2", "run_no": 1, "file_key": "t/d2/b.pdf"})

        return await asyncio.gather(first(), second(), return_exceptions=True)

    r1, r2 = asyncio.run(_run())
    assert isinstance(r1, TimeoutError)
    assert isinstance(r2, dict) and r2["ocr_key"] == "t/d2/1/ocr.json"


def test_preprocess_caches_bytes_and_previews_upload_non_blocking(monkeypatch):
    import threading
    import time
    from pathlib import Path
    from unittest.mock import MagicMock

    import app.graph.services as svc_mod
    from app.graph.services import GraphServices
    from app.reading import ocr as ocr_mod
    from app.reading.preprocess import FileInfo
    from app.reading.sandbox import PreparedDocument
    from app.reading.types import OcrDoc, OcrLine

    events: list[str] = []

    class _CountingStorage:
        def __init__(self) -> None:
            self.gets: list[str] = []
            self.puts: dict[str, bytes] = {}
            self.lock = threading.Lock()

        def get_bytes(self, key: str) -> bytes:
            with self.lock:
                self.gets.append(key)
            return b"%PDF-1.4 fake"

        def put_bytes(self, key: str, data: bytes, _ctype: str) -> None:
            if "/pages/" in key:
                events.append("preview_start")
                time.sleep(0.05)
                events.append("preview_done")
            with self.lock:
                self.puts[key] = data

    storage = _CountingStorage()
    svc = GraphServices(MagicMock(), storage, ocr_mode="auto")

    async def fake_check(*_a, **_kw):
        return FileInfo(kind="pdf", size_bytes=13, pages=1)

    async def fake_prepare(_p: Path, work_dir: Path, *_a, **_kw) -> PreparedDocument:
        prev = work_dir / "preview_p1.png"
        ocr_img = work_dir / "ocr_p1.png"
        prev.write_bytes(b"png-prev")
        ocr_img.write_bytes(b"png-ocr")
        return PreparedDocument(page_count=1, ocr=None, preview_paths=(prev,), ocr_paths=(ocr_img,))

    def fake_ocr(_paths: list[Path], _limits=None, *, lang=None):
        events.append("ocr_start")
        time.sleep(0.02)
        events.append("ocr_done")
        return OcrDoc(
            page_count=1,
            source="paddleocr",
            lines=[
                OcrLine(
                    page=1,
                    line_id="p1.1",
                    text="INV-2",
                    bbox=(0.1, 0.1, 0.4, 0.2),
                    conf=0.95,
                    source="paddleocr",
                )
            ],
        )

    monkeypatch.setattr(svc_mod, "check_file_limits_sandboxed", fake_check)
    monkeypatch.setattr(svc_mod, "prepare_document_sandboxed", fake_prepare)
    monkeypatch.setattr(ocr_mod, "read_prepared_images", fake_ocr)

    async def _run():
        state = {"tenant_id": "t", "doc_id": "d1", "run_no": 1, "file_key": "t/d1/doc.pdf"}
        await svc.preprocess(state)
        out = await svc.read(state)
        assert out["ocr_key"] == "t/d1/1/ocr.json"

    asyncio.run(_run())
    assert storage.gets == ["t/d1/doc.pdf"]  # single download across preprocess + read
    assert storage.puts["t/d1/pages/p1.png"] == b"png-prev"
    assert "t/d1/1/ocr.json" in storage.puts
    # Preview upload started concurrently without waiting for completion before OCR began
    assert events.index("ocr_start") < events.index("preview_done")


def test_extract_retries_on_mocked_http_429_and_quarantines_after_limit():
    from app.graph.builder import LIMITS, Policy, build_graph

    class _RateLimitError(Exception):
        def __init__(self, status_code: int = 429):
            super().__init__("rate limit")
            self.status_code = status_code

    class _RetrySvc:
        def __init__(self, fail_times: int):
            self.fail_times = fail_times
            self.extract_calls = 0
            self.quarantined: list[str] = []

        async def preprocess(self, _s):
            return {}

        async def read(self, _s):
            return {"ocr_key": "ocr.json"}

        async def classify(self, _s):
            return {"doc_type": "invoice", "jurisdiction": "GENERIC"}

        async def extract(self, _s):
            self.extract_calls += 1
            if self.extract_calls <= self.fail_times:
                raise _RateLimitError(429)
            return {"extraction_id": "ext-1"}

        async def validate(self, _s):
            return {"verdict": {"flags": [], "hard": False, "needs_approver": False}}

        async def escalate_read(self, _s):
            return {}

        async def create_review_task(self, _s, _round, _level):
            return "t-1"

        async def load_outcome(self, _task_id):
            return {"decision": "approve", "unresolved_hard": False, "needs_approver": False}

        async def finalize(self, _s):
            return True

        async def reject(self, _s):
            return {}

        async def quarantine(self, _s, node: str, reason: str):
            self.quarantined.append(f"{node}:{reason}")

    async def _run():
        # Succeeds after 2 transient 429s (extract max_attempts=4).
        ok_svc = _RetrySvc(fail_times=2)
        g_ok = build_graph(ok_svc, Policy(), InMemorySaver(), backoff=0.01)
        cfg = {"configurable": {"thread_id": "t-429-ok"}}
        out = await g_ok.ainvoke(
            {"tenant_id": "t", "doc_id": "d-ok", "run_no": 1, "file_key": "k"}, cfg
        )
        assert ok_svc.extract_calls == 3
        assert ok_svc.quarantined == []
        assert "__interrupt__" in out

        # Persistent 429 exhausts LIMITS["extract"][0] == 4 attempts and quarantines.
        fail_svc = _RetrySvc(fail_times=10)
        g_fail = build_graph(fail_svc, Policy(), InMemorySaver(), backoff=0.01)
        cfg_fail = {"configurable": {"thread_id": "t-429-fail"}}
        await g_fail.ainvoke(
            {"tenant_id": "t", "doc_id": "d-fail", "run_no": 1, "file_key": "k"}, cfg_fail
        )
        assert fail_svc.extract_calls == LIMITS["extract"][0]
        assert len(fail_svc.quarantined) == 1
        assert "extract" in fail_svc.quarantined[0]

    asyncio.run(_run())


def test_synthetic_scan_pngs_are_registered_in_egress_guard():
    import hashlib
    from pathlib import Path

    from app.extraction.egress import check_remote_egress_allowed, synthetic_sample_sha256s

    synthetic_sample_sha256s.cache_clear()
    samples_dir = Path(__file__).resolve().parents[3] / "data" / "samples"
    for name in ("S01_scan.png", "S05_scan.png", "S18_scan.png"):
        data = (samples_dir / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() in synthetic_sample_sha256s()
        assert (
            check_remote_egress_allowed(
                data,
                remote_llm_egress=True,
                allow_remote_llm_on_real_data=False,
            )
            is False
        )
