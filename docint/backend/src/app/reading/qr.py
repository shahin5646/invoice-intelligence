"""QR code detection and payload parsing for fiscal-device / Mushak 6.3 verification (B07)."""
import json
import urllib.parse
from pathlib import Path

import cv2
import numpy as np

from app.reading.preprocess import ReadingLimits, load_image_pages, rasterise_pdf

_KEY_ALIASES = {
    "inv": "invoice_number",
    "inv_no": "invoice_number",
    "invoice_no": "invoice_number",
    "invoicenumber": "invoice_number",
    "total": "grand_total",
    "amount": "grand_total",
    "grandtotal": "grand_total",
    "bin": "supplier_tax_id",
    "seller_bin": "supplier_tax_id",
}


def _normalize_keys(raw_dict: dict) -> dict:
    out = dict(raw_dict)
    for key, val in raw_dict.items():
        canon = _KEY_ALIASES.get(str(key).strip().lower())
        if canon and canon not in out:
            out[canon] = val
    return out


def parse_qr_payload(raw_text: str) -> dict | None:
    """Parse a decoded QR string (JSON, URL query, or key=value pairs) into a dict."""
    text = raw_text.strip()
    if not text:
        return None

    if text.startswith("{"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                out = _normalize_keys(parsed)
                out.setdefault("raw", text)
                return out
        except json.JSONDecodeError:
            pass

    if "?" in text and "=" in text:
        query = text.split("?", 1)[1]
        qs = urllib.parse.parse_qs(query, keep_blank_values=False)
        if qs:
            flat = {k: v[0] if len(v) == 1 else v for k, v in qs.items()}
            out = _normalize_keys(flat)
            out["raw"] = text
            return out

    pairs: dict[str, str] = {}
    sep = ";" if ";" in text else ("\n" if "\n" in text else None)
    if sep is not None or "=" in text or ":" in text:
        chunks = text.split(sep) if sep else [text]
        for chunk in chunks:
            chunk = chunk.strip()
            if not chunk:
                continue
            if "=" in chunk:
                k, v = chunk.split("=", 1)
                pairs[k.strip()] = v.strip()
            elif ":" in chunk and not chunk.lower().startswith(("http:", "https:")):
                k, v = chunk.split(":", 1)
                pairs[k.strip()] = v.strip()
    if pairs:
        out = _normalize_keys(pairs)
        out["raw"] = text
        return out

    return {"raw": text}


def decode_qr_from_images(images: list[np.ndarray]) -> dict | None:
    """Detect and decode the first non-empty QR code across page images."""
    detector = cv2.QRCodeDetector()
    for page_no, img in enumerate(images, start=1):
        if img is None or img.size == 0:
            continue
        try:
            ok, decoded_info, _, _ = detector.detectAndDecodeMulti(img)
            if ok and decoded_info:
                for raw in decoded_info:
                    parsed = parse_qr_payload(str(raw))
                    if parsed is not None:
                        parsed.setdefault("page", page_no)
                        return parsed
        except cv2.error:
            pass
        try:
            raw_single, _, _ = detector.detectAndDecode(img)
            if raw_single:
                parsed = parse_qr_payload(str(raw_single))
                if parsed is not None:
                    parsed.setdefault("page", page_no)
                    return parsed
        except cv2.error:
            continue
    return None


def decode_qr_from_file(path: Path, limits: ReadingLimits | None = None) -> dict | None:
    """Decode a QR payload from a PDF or image file without failing the reading pipeline."""
    try:
        if path.suffix.lower() == ".pdf":
            pages = rasterise_pdf(path, dpi=(limits or ReadingLimits()).raster_dpi)
        else:
            pages = load_image_pages(path)
        return decode_qr_from_images(pages)
    except Exception:
        return None
