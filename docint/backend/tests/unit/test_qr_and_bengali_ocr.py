"""Unit tests for QR payload decoding (P1.1) and Bengali/bilingual OCR routing (P1.2)."""
import numpy as np

from app.extraction.normalize import Invoice
from app.reading import ocr as ocr_mod
from app.reading.qr import decode_qr_from_images, parse_qr_payload
from app.rules.packs.bd_vat import rule_b07
from app.rules.registry import RuleContext


def test_parse_qr_payload_json_url_and_kv():
    p_json = parse_qr_payload('{"invoice_no": "M63-001", "total": "1150.00"}')
    assert p_json is not None
    assert p_json["invoice_number"] == "M63-001"
    assert p_json["grand_total"] == "1150.00"

    p_url = parse_qr_payload("https://nbr.gov.bd/qr?inv=INV-99&amount=2500.50")
    assert p_url is not None
    assert p_url["invoice_number"] == "INV-99"
    assert p_url["grand_total"] == "2500.50"

    p_kv = parse_qr_payload("invoice_number=M63-77;grand_total=500.00")
    assert p_kv is not None
    assert p_kv["invoice_number"] == "M63-77"
    assert p_kv["grand_total"] == "500.00"

    assert parse_qr_payload("   ") is None


def test_decode_qr_from_images_wires_into_b07(monkeypatch):
    class FakeDetector:
        def detectAndDecodeMulti(self, img):
            return True, ['{"invoice_number": "M63-1", "grand_total": "1150.00"}'], None, None

        def detectAndDecode(self, img):
            return "", None, None

    monkeypatch.setattr("app.reading.qr.cv2.QRCodeDetector", FakeDetector)
    img = np.zeros((32, 32, 3), dtype=np.uint8)
    payload = decode_qr_from_images([img])
    assert payload is not None
    assert payload["invoice_number"] == "M63-1"
    assert payload["page"] == 1

    inv = Invoice(invoice_number="M63-1", grand_total="1150.00")
    # Unverified QR signature raises B07 hard issue
    issues_unverified = rule_b07(inv, RuleContext(qr_payload=payload, qr_verified=False))
    assert [i.rule_id for i in issues_unverified] == ["B07"]
    # Verified matching QR passes B07
    issues_ok = rule_b07(inv, RuleContext(qr_payload=payload, qr_verified=True))
    assert issues_ok == []


def test_bengali_ocr_lang_mapping_and_tesseract_routing(monkeypatch):
    assert ocr_mod.resolve_tesseract_lang("en") == "eng"
    assert ocr_mod.resolve_tesseract_lang("bn") == "ben"
    assert ocr_mod.resolve_tesseract_lang("en+bn") == "eng+ben"

    seen_langs: list[str] = []

    def fake_image_to_data(_img, *, lang="eng", output_type=None):
        seen_langs.append(lang)
        return {
            "text": ["চালান", "নং", "১০১"],
            "conf": ["92", "89", "95"],
            "block_num": [1, 1, 1],
            "par_num": [1, 1, 1],
            "line_num": [1, 1, 1],
            "left": [10, 40, 70],
            "top": [10, 10, 10],
            "width": [25, 25, 25],
            "height": [12, 12, 12],
        }

    monkeypatch.setattr(ocr_mod.pytesseract, "image_to_data", fake_image_to_data)
    img = np.zeros((100, 200, 3), dtype=np.uint8)
    doc = ocr_mod.run_tesseract([img], lang="en+bn")
    assert seen_langs == ["eng+ben"]
    assert doc.source == "tesseract"
    assert len(doc.lines) == 1
    assert "চালান" in doc.lines[0].text
