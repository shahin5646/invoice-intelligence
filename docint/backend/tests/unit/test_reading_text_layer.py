import re
from pathlib import Path

import pypdfium2 as pdfium
import pytest

from app.reading.digital_pdf import read_digital_pdf

SAMPLES_DIR = Path(__file__).resolve().parents[3] / "data" / "samples"
LINE_ID_RE = re.compile(r"^p\d+\.\d+$")


@pytest.mark.parametrize("sample_no", range(1, 16))
def test_text_layer_reads_synthetic_samples_with_valid_boxes(sample_no):
    pdf_path = SAMPLES_DIR / f"S{sample_no:02d}.pdf"
    doc = read_digital_pdf(pdf_path)

    assert doc.page_count >= 1
    assert doc.source == "text_layer"
    assert doc.has_usable_text()
    assert len(doc.lines) >= 10

    seen_ids = set()
    for line in doc.lines:
        assert LINE_ID_RE.match(line.line_id)
        assert line.line_id not in seen_ids
        seen_ids.add(line.line_id)
        x0, y0, x1, y1 = line.bbox
        assert 0.0 <= x0 < x1 <= 1.0
        assert 0.0 <= y0 < y1 <= 1.0
        assert line.conf == 1.0
        assert line.source == "text_layer"

    numbered = doc.to_numbered_text()
    assert "p1.1 " in numbered


def test_text_layer_blank_pdf_has_no_usable_text(tmp_path):
    pdf_path = tmp_path / "blank.pdf"
    pdf = pdfium.PdfDocument.new()
    pdf.new_page(595, 842)
    pdf.new_page(595, 842)
    pdf.save(str(pdf_path))
    pdf.close()

    doc = read_digital_pdf(pdf_path)
    assert doc.page_count == 2
    assert doc.lines == []
    assert not doc.has_usable_text()
