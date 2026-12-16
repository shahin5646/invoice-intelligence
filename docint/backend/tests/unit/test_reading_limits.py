import pypdfium2 as pdfium
import pytest
from PIL import Image

from app.core.config import load
from app.reading.preprocess import FileRejectedError, ReadingLimits, check_file_limits


def _make_pdf(path, num_pages: int, width_pt: float = 595, height_pt: float = 842) -> None:
    doc = pdfium.PdfDocument.new()
    for _ in range(num_pages):
        doc.new_page(width_pt, height_pt)
    doc.save(str(path))
    doc.close()


def _make_png(path, width: int, height: int) -> None:
    Image.new("RGB", (width, height), color=(255, 255, 255)).save(path, format="PNG")


def test_valid_pdf_and_image_pass_limits(tmp_path):
    pdf_path = tmp_path / "ok.pdf"
    _make_pdf(pdf_path, num_pages=2)
    info = check_file_limits(pdf_path, ReadingLimits(max_file_mb=10, max_pages=5, max_pixels=25_000_000))
    assert info.kind == "pdf" and info.pages == 2

    img_path = tmp_path / "ok.png"
    _make_png(img_path, 400, 300)
    img_info = check_file_limits(img_path, ReadingLimits(max_file_mb=10, max_pages=5, max_pixels=25_000_000))
    assert img_info.kind == "image" and img_info.pages == 1


def test_oversize_file_rejected_with_reason(tmp_path):
    path = tmp_path / "big.pdf"
    path.write_bytes(b"%PDF-1.4\n" + b"0" * (2 * 1024 * 1024))
    with pytest.raises(FileRejectedError) as exc:
        check_file_limits(path, ReadingLimits(max_file_mb=1))
    assert exc.value.code == "oversize"
    assert "1 MB" in exc.value.reason


def test_over_page_pdf_rejected_with_reason(tmp_path):
    path = tmp_path / "many.pdf"
    _make_pdf(path, num_pages=6)
    with pytest.raises(FileRejectedError) as exc:
        check_file_limits(path, ReadingLimits(max_pages=5))
    assert exc.value.code == "over_pages"
    assert "6" in exc.value.reason and "5" in exc.value.reason


def test_over_pixel_image_and_pdf_rejected_with_reason(tmp_path):
    img_path = tmp_path / "huge.png"
    _make_png(img_path, 200, 200)
    with pytest.raises(FileRejectedError) as exc:
        check_file_limits(img_path, ReadingLimits(max_pixels=10_000))
    assert exc.value.code == "over_pixels"
    assert "10000" in exc.value.reason

    pdf_path = tmp_path / "huge_page.pdf"
    _make_pdf(pdf_path, num_pages=1, width_pt=5000, height_pt=5000)
    with pytest.raises(FileRejectedError) as exc2:
        check_file_limits(pdf_path, ReadingLimits(max_pixels=1_000_000))
    assert exc2.value.code == "over_pixels"
    assert "1000000" in exc2.value.reason


def test_corrupt_files_rejected_with_reason(tmp_path):
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    with pytest.raises(FileRejectedError) as exc_empty:
        check_file_limits(empty)
    assert exc_empty.value.code == "corrupt"
    assert "empty" in exc_empty.value.reason

    bad_pdf = tmp_path / "bad.pdf"
    bad_pdf.write_bytes(b"%PDF-1.4\nnot-a-valid-xref")
    with pytest.raises(FileRejectedError) as exc_pdf:
        check_file_limits(bad_pdf)
    assert exc_pdf.value.code == "corrupt"

    bad_img = tmp_path / "bad.png"
    bad_img.write_bytes(b"\x89PNG\r\n\x1a\ncorrupted-bytes")
    with pytest.raises(FileRejectedError) as exc_img:
        check_file_limits(bad_img)
    assert exc_img.value.code == "corrupt"


def test_config_reads_file_and_page_limits(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:5432/docint")
    monkeypatch.setenv("MAX_FILE_MB", "7")
    monkeypatch.setenv("MAX_PAGES", "3")
    s = load()
    assert s.max_file_mb == 7 and s.max_pages == 3
