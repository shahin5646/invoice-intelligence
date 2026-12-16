"""Child-process entry point for sandboxed parsing, rendering, and OCR."""
import importlib
import json
import sys
from pathlib import Path

from app.reading.preprocess import FileRejectedError, ReadingLimits


def _serialize_ocr_doc(doc) -> dict:
    return {
        "page_count": doc.page_count,
        "source": doc.source,
        "lines": [
            {
                "page": ln.page,
                "line_id": ln.line_id,
                "text": ln.text,
                "bbox": list(ln.bbox),
                "conf": ln.conf,
                "source": ln.source,
            }
            for ln in doc.lines
        ],
    }


def _check_limits_entry(path_str: str, limits_dict: dict) -> dict:
    from app.reading.preprocess import check_file_limits

    limits = ReadingLimits(**limits_dict)
    info = check_file_limits(Path(path_str), limits)
    return {
        "ok": True,
        "result": {
            "kind": info.kind,
            "size_bytes": info.size_bytes,
            "pages": info.pages,
        },
    }


def _prepare_doc_entry(path_str: str, work_dir_str: str, limits_dict: dict, ocr_mode: str) -> dict:
    import cv2
    import numpy as np
    import pypdfium2 as pdfium

    from app.reading.digital_pdf import read_digital_pdf
    from app.reading.preprocess import check_file_limits, cleanup_scan, load_image_pages
    from app.reading.qr import decode_qr_from_images
    from app.reading.types import OcrDoc

    limits = ReadingLimits(**limits_dict)
    path = Path(path_str)
    work_dir = Path(work_dir_str)
    work_dir.mkdir(parents=True, exist_ok=True)

    info = check_file_limits(path, limits)
    preview_paths: list[str] = []
    ocr_paths: list[str] = []
    ocr_doc: OcrDoc | None = None
    ocr_disabled_scan = False

    if info.kind == "pdf":
        # Open untrusted PDF once inside sandbox: render raster pages, previews, and check digital text.
        raw_pages: list[np.ndarray] = []
        render_scale = limits.raster_dpi / 72.0
        preview_scale = 1.5 / render_scale if render_scale > 1.5 else 1.0
        pdf = pdfium.PdfDocument(str(path))
        try:
            for idx in range(len(pdf)):
                pil_img = pdf[idx].render(scale=render_scale).to_pil().convert("RGB")
                if preview_scale < 1.0:
                    pw = max(1, int(round(pil_img.width * preview_scale)))
                    ph = max(1, int(round(pil_img.height * preview_scale)))
                    prev_pil = pil_img.resize((pw, ph))
                else:
                    prev_pil = pil_img
                p_path = work_dir / f"preview_p{idx + 1}.png"
                prev_pil.save(p_path, format="PNG")
                preview_paths.append(str(p_path))
                raw_pages.append(cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR))
        finally:
            pdf.close()

        qr_payload = decode_qr_from_images(raw_pages)
        digital = read_digital_pdf(path)
        if ocr_mode == "digital":
            ocr_doc = digital
            ocr_disabled_scan = not digital.has_usable_text()
        elif digital.has_usable_text():
            ocr_doc = digital
        else:
            for idx, page_img in enumerate(raw_pages, start=1):
                cleaned = cleanup_scan(page_img)
                o_path = work_dir / f"ocr_p{idx}.png"
                cv2.imwrite(str(o_path), cleaned)
                ocr_paths.append(str(o_path))
    else:
        raw_pages = load_image_pages(path)
        if raw_pages:
            prev_path = work_dir / "preview_p1.png"
            cv2.imwrite(str(prev_path), raw_pages[0])
            preview_paths.append(str(prev_path))
        qr_payload = decode_qr_from_images(raw_pages)
        if ocr_mode == "digital":
            ocr_doc = OcrDoc(page_count=len(raw_pages) or 1, source="digital", lines=[])
            ocr_disabled_scan = True
        else:
            for idx, page_img in enumerate(raw_pages, start=1):
                cleaned = cleanup_scan(page_img)
                o_path = work_dir / f"ocr_p{idx}.png"
                cv2.imwrite(str(o_path), cleaned)
                ocr_paths.append(str(o_path))

    return {
        "ok": True,
        "result": {
            "page_count": info.pages,
            "ocr": _serialize_ocr_doc(ocr_doc) if ocr_doc is not None else None,
            "ocr_disabled_scan": ocr_disabled_scan,
            "qr_payload": qr_payload,
            "preview_paths": preview_paths,
            "ocr_paths": ocr_paths,
        },
    }


def _read_doc_entry(path_str: str, limits_dict: dict) -> dict:
    from app.reading.ocr import read_document

    limits = ReadingLimits(**limits_dict)
    doc = read_document(Path(path_str), limits)
    return {"ok": True, "result": _serialize_ocr_doc(doc)}


def main() -> None:
    req = json.loads(sys.stdin.read())
    target = req["target"]
    args = req.get("args", [])
    kwargs = req.get("kwargs", {})

    try:
        if target == "read_document":
            out = _read_doc_entry(*args, **kwargs)
        elif target == "prepare_document":
            out = _prepare_doc_entry(*args, **kwargs)
        elif target == "check_file_limits":
            out = _check_limits_entry(*args, **kwargs)
        else:
            mod_name, fn_name = target.rsplit(":", 1)
            fn = getattr(importlib.import_module(mod_name), fn_name)
            out = {"ok": True, "result": fn(*args, **kwargs)}
    except FileRejectedError as exc:
        out = {"ok": False, "error_type": "FileRejectedError", "code": exc.code, "reason": exc.reason}
    sys.stdout.buffer.write((json.dumps(out, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
