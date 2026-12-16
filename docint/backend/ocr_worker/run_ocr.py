"""Isolated Python 3.13 OCR subprocess worker (RapidOCR/ONNXRuntime for EN, PaddleOCR fallback for BN)."""
import argparse
import json
import logging
import os
import sys
from pathlib import Path

os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")

from PIL import Image  # noqa: E402
from rapidocr import RapidOCR  # type: ignore  # noqa: E402

# Keep RapidOCR logger quiet on stdout so JSON-lines IPC stays clean.
logging.getLogger("RapidOCR").setLevel(logging.WARNING)

_PADDLE_LANG_MAP = {
    "en": "en",
    "eng": "en",
    "bn": "bn",
    "ben": "bn",
    "en+bn": "bn",
    "eng+ben": "bn",
}


def resolve_paddle_lang(lang: str) -> str:
    return _PADDLE_LANG_MAP.get(lang.strip().lower(), "en")


def _box_to_xyxy(box) -> list[float]:
    xs = [float(p[0]) for p in box]
    ys = [float(p[1]) for p in box]
    return [min(xs), min(ys), max(xs), max(ys)]


def _extract_page(ocr: object, image_path: Path) -> dict:
    with Image.open(image_path) as img:
        width, height = img.size

    lines = []
    if isinstance(ocr, RapidOCR):
        res = ocr(str(image_path))
        if res and res.txts:
            boxes = res.boxes if res.boxes is not None else []
            scores = res.scores if res.scores is not None else [1.0] * len(res.txts)
            for idx, text in enumerate(res.txts):
                t = str(text).strip()
                if not t:
                    continue
                bbox = _box_to_xyxy(boxes[idx]) if idx < len(boxes) else [0.0, 0.0, 0.0, 0.0]
                conf = float(scores[idx]) if idx < len(scores) else 0.0
                lines.append({"text": t, "bbox": bbox, "conf": conf})
        return {"width": width, "height": height, "lines": lines}

    for res in ocr.predict(str(image_path)):
        texts = res.get("rec_texts") or []
        scores = res.get("rec_scores") or []
        boxes = res.get("rec_boxes")
        if boxes is None:
            polys = res.get("rec_polys") or res.get("dt_polys") or []
            boxes = [
                [min(p[:, 0]), min(p[:, 1]), max(p[:, 0]), max(p[:, 1])]
                for p in polys
            ]
        for text, conf, box in zip(texts, scores, boxes):
            t = str(text).strip()
            if not t:
                continue
            x0, y0, x1, y1 = [float(v) for v in box[:4]]
            lines.append({"text": t, "bbox": [x0, y0, x1, y1], "conf": float(conf)})

    return {"width": width, "height": height, "lines": lines}


def _get_model(cache: dict[str, object], lang: str) -> object:
    resolved = resolve_paddle_lang(lang)
    engine = os.environ.get("OCR_ENGINE", "rapidocr").strip().lower()
    if resolved == "en" and engine != "paddle":
        key = "rapidocr:en"
        if key not in cache:
            cache[key] = RapidOCR()
        return cache[key]
    key = f"paddle:{resolved}"
    if key not in cache:
        from paddleocr import PaddleOCR  # type: ignore

        cache[key] = PaddleOCR(
            lang=resolved,
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            enable_mkldnn=False,
        )
    return cache[key]


def _serve() -> None:
    cache: dict[str, object] = {}
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            ocr = _get_model(cache, str(req.get("lang") or "en"))
            paths = [Path(p) for p in req.get("paths", [])]
            pages = [_extract_page(ocr, p) for p in paths]
            resp = {"ok": True, "pages": pages}
        except Exception as exc:
            resp = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        sys.stdout.buffer.write((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run PaddleOCR on page images.")
    parser.add_argument("--lang", default="en", help="OCR language (en, bn, en+bn)")
    parser.add_argument("--serve", action="store_true", help="Keep models warm and serve JSON-lines on stdin")
    parser.add_argument("images", nargs="*", help="Image paths")
    args = parser.parse_args()
    if args.serve:
        _serve()
        return
    if not args.images:
        parser.error("images are required unless --serve is specified")
    paths = [Path(p) for p in args.images]
    ocr = _get_model({}, args.lang)
    pages = [_extract_page(ocr, p) for p in paths]
    sys.stdout.buffer.write((json.dumps({"pages": pages}, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
