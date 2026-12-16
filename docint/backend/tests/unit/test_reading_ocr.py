import re
from pathlib import Path

import cv2
import numpy as np

from app.reading import ocr as ocr_mod
from app.reading.preprocess import cleanup_scan, rasterise_pdf

SAMPLES_DIR = Path(__file__).resolve().parents[3] / "data" / "samples"
LINE_ID_RE = re.compile(r"^p\d+\.\d+$")


def _rotate_image(img: np.ndarray, angle_deg: float) -> np.ndarray:
    h, w = img.shape[:2]
    mat = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle_deg, 1.0)
    return cv2.warpAffine(
        img, mat, (w, h), flags=cv2.INTER_CUBIC, borderValue=(255, 255, 255)
    )


def test_ocr_reads_rotated_sample_with_valid_boxes(tmp_path):
    pages = rasterise_pdf(SAMPLES_DIR / "S01.pdf", dpi=180)
    rotated = _rotate_image(pages[0], 6.0)
    img_path = tmp_path / "rotated_s01.png"
    cv2.imwrite(str(img_path), rotated)

    doc = ocr_mod.read_scan(img_path)
    assert doc.source == "paddleocr"
    assert doc.page_count == 1
    assert len(doc.lines) >= 5

    seen = set()
    for line in doc.lines:
        assert LINE_ID_RE.match(line.line_id)
        assert line.line_id not in seen
        seen.add(line.line_id)
        x0, y0, x1, y1 = line.bbox
        assert 0.0 <= x0 < x1 <= 1.0
        assert 0.0 <= y0 < y1 <= 1.0

    full_text = doc.to_numbered_text()
    assert "TAX INVOICE" in full_text or "11,800.00" in full_text or "SYN/26-27/0001" in full_text


def test_ocr_tesseract_fallback_when_paddle_fails(tmp_path, monkeypatch):
    img = np.full((200, 400, 3), 255, dtype=np.uint8)
    cv2.putText(img, "INV-100", (20, 80), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2)
    img_path = tmp_path / "scan.png"
    cv2.imwrite(str(img_path), img)

    def boom(_images, timeout_s=120.0):
        raise RuntimeError("paddle unavailable")

    fake_tess = {
        "text": ["", "Invoice", "No:", "INV-100"],
        "conf": ["-1", "92", "90", "95"],
        "block_num": [0, 1, 1, 1],
        "par_num": [0, 1, 1, 1],
        "line_num": [0, 1, 1, 1],
        "left": [0, 20, 110, 160],
        "top": [0, 50, 50, 50],
        "width": [0, 80, 40, 100],
        "height": [0, 30, 30, 30],
    }
    monkeypatch.setattr(ocr_mod, "run_paddleocr", boom)
    monkeypatch.setattr(ocr_mod.pytesseract, "image_to_data", lambda *a, **kw: fake_tess)

    doc = ocr_mod.read_scan(img_path)
    assert doc.source == "tesseract"
    assert len(doc.lines) == 1
    assert doc.lines[0].line_id == "p1.1"
    assert doc.lines[0].text == "Invoice No: INV-100"
    x0, y0, x1, y1 = doc.lines[0].bbox
    assert 0.0 <= x0 < x1 <= 1.0
    assert 0.0 <= y0 < y1 <= 1.0


def test_ocr_cleanup_scan_and_digital_routing():
    pages = rasterise_pdf(SAMPLES_DIR / "S01.pdf", dpi=150)
    cleaned = cleanup_scan(_rotate_image(pages[0], 5.0))
    assert cleaned.shape == pages[0].shape

    digital = ocr_mod.read_document(SAMPLES_DIR / "S01.pdf")
    assert digital.source == "text_layer"


def test_run_paddleocr_reuses_warm_worker_across_calls(tmp_path, monkeypatch):
    import subprocess
    import sys

    ocr_mod._reset_warm_proc()
    worker_script = tmp_path / "fake_warm_ocr.py"
    worker_script.write_text(
        "import json, sys\n"
        "for idx, line in enumerate(sys.stdin, 1):\n"
        "    req = json.loads(line)\n"
        "    resp = {'ok': True, 'pages': [{'width': 80, 'height': 40, 'lines': ["
        "{'text': req['paths'][0], 'bbox': [8, 4, 40, 12], 'conf': 0.99}]}]}\n"
        "    sys.stdout.write(json.dumps(resp) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )

    spawns = 0
    real_popen = subprocess.Popen

    def fake_popen(*_args, **kwargs):
        nonlocal spawns
        spawns += 1
        return real_popen([sys.executable, str(worker_script)], **kwargs)

    monkeypatch.setattr(ocr_mod.subprocess, "Popen", fake_popen)
    try:
        img = np.full((40, 80, 3), 255, dtype=np.uint8)
        r1 = ocr_mod.run_paddleocr([img], timeout_s=10.0)
        r2 = ocr_mod.run_paddleocr([img], timeout_s=10.0)
        assert spawns == 1
        assert r1.lines[0].line_id == "p1.1"
        assert r2.lines[0].line_id == "p1.1"
        assert r1.source == "paddleocr"
    finally:
        ocr_mod._reset_warm_proc()


def test_run_paddleocr_recycles_warm_worker_after_n_calls(tmp_path, monkeypatch):
    import subprocess
    import sys

    ocr_mod._reset_warm_proc()
    worker_script = tmp_path / "fake_recycle_ocr.py"
    worker_script.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    resp = {'ok': True, 'pages': [{'width': 80, 'height': 40, 'lines': ["
        "{'text': req['paths'][0], 'bbox': [8, 4, 40, 12], 'conf': 0.99}]}]}\n"
        "    sys.stdout.write(json.dumps(resp) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )

    spawns = 0
    real_popen = subprocess.Popen

    def fake_popen(*_args, **kwargs):
        nonlocal spawns
        spawns += 1
        return real_popen([sys.executable, str(worker_script)], **kwargs)

    monkeypatch.setenv("OCR_WORKER_RECYCLE_AFTER", "2")
    monkeypatch.setattr(ocr_mod.subprocess, "Popen", fake_popen)
    try:
        img = np.full((40, 80, 3), 255, dtype=np.uint8)
        ocr_mod.run_paddleocr([img], timeout_s=10.0)
        ocr_mod.run_paddleocr([img], timeout_s=10.0)
        assert spawns == 1
        ocr_mod.run_paddleocr([img], timeout_s=10.0)
        assert spawns == 2
    finally:
        ocr_mod._reset_warm_proc()
