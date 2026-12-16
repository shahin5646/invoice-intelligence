"""Digital PDF text-layer reader emitting numbered lines with normalised 0..1 bounding boxes."""
from pathlib import Path

import pdfplumber

from app.reading.types import OcrDoc, OcrLine


def _clamp01(value: float) -> float:
    return round(max(0.0, min(1.0, value)), 4)


def read_digital_pdf(path: Path) -> OcrDoc:
    """Extract text lines with p{page}.{line} IDs and normalised [0, 1] boxes from a PDF text layer."""
    lines: list[OcrLine] = []
    with pdfplumber.open(path) as pdf:
        page_count = len(pdf.pages)
        for page_no, page in enumerate(pdf.pages, start=1):
            width = float(page.width or 1.0)
            height = float(page.height or 1.0)
            raw_lines = page.extract_text_lines(layout=False, strip=True)
            line_no = 0
            for item in raw_lines:
                text = (item.get("text") or "").strip()
                if not text:
                    continue
                line_no += 1
                x0 = _clamp01(float(item["x0"]) / width)
                y0 = _clamp01(float(item["top"]) / height)
                x1 = _clamp01(float(item["x1"]) / width)
                y1 = _clamp01(float(item["bottom"]) / height)
                lines.append(
                    OcrLine(
                        page=page_no,
                        line_id=f"p{page_no}.{line_no}",
                        text=text,
                        bbox=(x0, y0, x1, y1),
                        conf=1.0,
                        source="text_layer",
                    )
                )
    return OcrDoc(lines=lines, page_count=page_count, source="text_layer")
