"""OCR readers: PaddleOCR (isolated Python 3.12/3.13 subprocess) with Tesseract fallback."""
import atexit
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
import pytesseract
from PIL import Image

from app.reading.digital_pdf import read_digital_pdf
from app.reading.preprocess import (
    ReadingLimits,
    check_file_limits,
    cleanup_scan,
    load_image_pages,
    rasterise_pdf,
)
from app.reading.types import OcrDoc, OcrLine

BACKEND_DIR = Path(__file__).resolve().parents[3]
OCR_WORKER_SCRIPT = BACKEND_DIR / "ocr_worker" / "run_ocr.py"


def _worker_python() -> Path:
    venv_dir = BACKEND_DIR / "ocr_worker" / ".venv"
    if sys.platform == "win32":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _clamp01(value: float) -> float:
    return round(max(0.0, min(1.0, value)), 4)


_TESS_LANG_MAP = {
    "en": "eng",
    "eng": "eng",
    "bn": "ben",
    "ben": "ben",
    "en+bn": "eng+ben",
    "eng+ben": "eng+ben",
}


def resolve_tesseract_lang(lang: str) -> str:
    return _TESS_LANG_MAP.get(lang.strip().lower(), "eng")


_PADDLE_LOCK = threading.Lock()
_WARM_PROC: subprocess.Popen[str] | None = None
_WARM_QUEUE: queue.Queue[str | None] | None = None
_WARM_CALLS = 0


def _recycle_after() -> int:
    try:
        return max(0, int(os.environ.get("OCR_WORKER_RECYCLE_AFTER", "0")))
    except ValueError:
        return 0


def _ocr_worker_env() -> dict[str, str]:
    keep = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "HOME", "OCR_ENGINE")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env["NO_PROXY"] = "*"
    env["HTTP_PROXY"] = ""
    env["HTTPS_PROXY"] = ""
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = os.environ.get(
        "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True"
    )
    return env


def _reset_warm_proc() -> None:
    global _WARM_PROC, _WARM_QUEUE, _WARM_CALLS
    if _WARM_PROC is not None:
        try:
            _WARM_PROC.kill()
            _WARM_PROC.wait(timeout=2)
        except Exception:
            pass
    _WARM_PROC = None
    _WARM_QUEUE = None
    _WARM_CALLS = 0


atexit.register(_reset_warm_proc)


def _ensure_warm_proc(py_exe: Path) -> tuple[subprocess.Popen[str], queue.Queue[str | None]]:
    global _WARM_PROC, _WARM_QUEUE
    if _WARM_PROC is not None and _WARM_PROC.poll() is None and _WARM_QUEUE is not None:
        return _WARM_PROC, _WARM_QUEUE
    _reset_warm_proc()
    proc_kwargs: dict = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.DEVNULL,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
        "env": _ocr_worker_env(),
    }
    if sys.platform == "win32":
        proc_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(
        [str(py_exe), str(OCR_WORKER_SCRIPT), "--serve"], **proc_kwargs
    )
    out_q: queue.Queue[str | None] = queue.Queue()

    def _reader() -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                if line.strip().startswith("{"):
                    out_q.put(line)
        finally:
            out_q.put(None)

    threading.Thread(target=_reader, daemon=True).start()
    _WARM_PROC = proc
    _WARM_QUEUE = out_q
    return proc, out_q


def run_paddleocr_paths(img_paths: list[str | Path], timeout_s: float = 180.0, lang: str = "en") -> OcrDoc:
    """Run PaddleOCR via the persistent warm subprocess on existing PNG paths and normalise boxes."""
    global _WARM_CALLS
    py_exe = _worker_python()
    if not py_exe.is_file() or not OCR_WORKER_SCRIPT.is_file():
        raise RuntimeError("PaddleOCR worker environment is not installed")

    str_paths = [str(p) for p in img_paths]
    req_line = json.dumps({"lang": lang, "paths": str_paths}, ensure_ascii=False) + "\n"
    with _PADDLE_LOCK:
        proc, out_q = _ensure_warm_proc(py_exe)
        assert proc.stdin is not None
        try:
            proc.stdin.write(req_line)
            proc.stdin.flush()
        except OSError as exc:
            _reset_warm_proc()
            raise RuntimeError(f"PaddleOCR worker pipe failed: {exc}") from exc

        try:
            resp_line = out_q.get(timeout=timeout_s)
        except queue.Empty as exc:
            _reset_warm_proc()
            raise TimeoutError(f"PaddleOCR timed out after {timeout_s}s") from exc

        if resp_line is None:
            rc = proc.poll()
            _reset_warm_proc()
            raise RuntimeError(f"PaddleOCR worker exited unexpectedly (rc={rc})")

        payload = json.loads(resp_line)
        if not payload.get("ok"):
            raise RuntimeError(f"PaddleOCR failed: {payload.get('error', 'unknown error')}")
        _WARM_CALLS += 1
        recycle_n = _recycle_after()
        if recycle_n > 0 and _WARM_CALLS >= recycle_n:
            _reset_warm_proc()

    lines: list[OcrLine] = []
    for page_no, page in enumerate(payload["pages"], start=1):
        w = max(float(page["width"]), 1.0)
        h = max(float(page["height"]), 1.0)
        sorted_items = sorted(page["lines"], key=lambda item: (item["bbox"][1], item["bbox"][0]))
        for line_no, item in enumerate(sorted_items, start=1):
            x0, y0, x1, y1 = item["bbox"]
            lines.append(
                OcrLine(
                    page=page_no,
                    line_id=f"p{page_no}.{line_no}",
                    text=item["text"],
                    bbox=(_clamp01(x0 / w), _clamp01(y0 / h), _clamp01(x1 / w), _clamp01(y1 / h)),
                    conf=round(float(item["conf"]), 4),
                    source="paddleocr",
                )
            )
    return OcrDoc(lines=lines, page_count=len(str_paths), source="paddleocr")


def run_paddleocr(images: list[np.ndarray], timeout_s: float = 180.0, lang: str = "en") -> OcrDoc:
    """Run PaddleOCR via a persistent warm Python subprocess and normalise boxes to 0..1."""
    with tempfile.TemporaryDirectory(prefix="docint_ocr_") as tmp_dir:
        img_paths: list[str] = []
        for idx, img in enumerate(images, start=1):
            p = Path(tmp_dir) / f"page_{idx}.png"
            cv2.imwrite(str(p), img)
            img_paths.append(str(p))
        return run_paddleocr_paths(img_paths, timeout_s=timeout_s, lang=lang)


def run_tesseract(images: list[np.ndarray], lang: str = "en") -> OcrDoc:
    """Fallback OCR using pytesseract grouped by (block, paragraph, line)."""
    tess_lang = resolve_tesseract_lang(lang)
    lines: list[OcrLine] = []
    for page_no, img in enumerate(images, start=1):
        h, w = img.shape[:2]
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        data = pytesseract.image_to_data(
            Image.fromarray(rgb), lang=tess_lang, output_type=pytesseract.Output.DICT
        )
        grouped: dict[tuple[int, int, int], list[tuple[str, float, int, int, int, int]]] = defaultdict(list)
        n = len(data["text"])
        for i in range(n):
            text = (data["text"][i] or "").strip()
            if not text:
                continue
            conf = max(0.0, float(data["conf"][i]) / 100.0)
            key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
            x = int(data["left"][i])
            y = int(data["top"][i])
            bw = int(data["width"][i])
            bh = int(data["height"][i])
            grouped[key].append((text, conf, x, y, x + bw, y + bh))

        line_no = 0
        for key in sorted(grouped):
            words = grouped[key]
            line_no += 1
            text = " ".join(item[0] for item in words)
            avg_conf = sum(item[1] for item in words) / len(words)
            x0 = min(item[2] for item in words)
            y0 = min(item[3] for item in words)
            x1 = max(item[4] for item in words)
            y1 = max(item[5] for item in words)
            lines.append(
                OcrLine(
                    page=page_no,
                    line_id=f"p{page_no}.{line_no}",
                    text=text,
                    bbox=(_clamp01(x0 / w), _clamp01(y0 / h), _clamp01(x1 / w), _clamp01(y1 / h)),
                    conf=round(avg_conf, 4),
                    source="tesseract",
                )
            )
    return OcrDoc(lines=lines, page_count=len(images), source="tesseract")


def read_scan(
    path: Path,
    limits: ReadingLimits | None = None,
    *,
    use_paddle: bool = True,
    lang: str | None = None,
) -> OcrDoc:
    """Validate limits, rasterise/load pages, clean up with OpenCV, and run PaddleOCR or Tesseract."""
    eff_limits = limits or ReadingLimits()
    eff_lang = lang or eff_limits.ocr_lang
    info = check_file_limits(path, eff_limits)
    dpi = eff_limits.raster_dpi
    raw_pages = rasterise_pdf(path, dpi=dpi) if info.kind == "pdf" else load_image_pages(path)
    cleaned = [cleanup_scan(p) for p in raw_pages]
    if use_paddle:
        try:
            return run_paddleocr(cleaned, lang=eff_lang)
        except Exception:
            pass
    return run_tesseract(cleaned, lang=eff_lang)


def read_prepared_images(
    ocr_paths: list[Path],
    limits: ReadingLimits | None = None,
    *,
    use_paddle: bool = True,
    lang: str | None = None,
) -> OcrDoc:
    """Run warm OCR on pre-cleaned PNG paths rendered inside the sandbox."""
    eff_limits = limits or ReadingLimits()
    eff_lang = lang or eff_limits.ocr_lang
    if use_paddle:
        try:
            return run_paddleocr_paths(ocr_paths, lang=eff_lang)
        except Exception:
            pass
    cleaned = [cv2.imread(str(p)) for p in ocr_paths]
    return run_tesseract([img for img in cleaned if img is not None], lang=eff_lang)


def read_document(path: Path, limits: ReadingLimits | None = None, *, lang: str | None = None) -> OcrDoc:
    """Text layer first for PDFs; fall back to scan cleanup + OCR when needed."""
    eff_limits = limits or ReadingLimits()
    info = check_file_limits(path, eff_limits)
    if info.kind == "pdf":
        digital = read_digital_pdf(path)
        if digital.has_usable_text():
            return digital
    return read_scan(path, eff_limits, lang=lang)
