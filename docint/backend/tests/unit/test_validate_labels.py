"""Unit tests for offline real-invoice label validator (evals/validate_labels.py)."""

import json
import sys
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parents[2] / "evals"
if str(EVALS_DIR) not in sys.path:
    sys.path.insert(0, str(EVALS_DIR))

from validate_labels import validate_labels_file  # noqa: E402


def _valid_row(doc_id: str = "INV_001", filename: str = "INV_001.pdf") -> dict:
    return {
        "id": doc_id,
        "file": filename,
        "scenario": "bd_vat_clean",
        "synthetic": False,
        "expected_rules": [],
        "fields": {
            "supplier_name": "Dhaka Paper Mills Ltd",
            "supplier_tax_id": "0001234560101",
            "invoice_number": "M63-2026-0412",
            "invoice_date": "2026-11-15",
            "currency": "BDT",
            "grand_total": "23000.00",
        },
        "subtotal": "20000.00",
        "subtotal_printed": True,
        "tax_lines": [{"label": "VAT", "rate": "15", "amount": "3000.00"}],
        "line_items": [{"description": "A4 Paper", "amount": "20000.00"}],
    }


def test_validate_labels_accepts_valid_jsonl(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "INV_001.pdf").write_bytes(b"%PDF-1.4\n")
    labels = tmp_path / "labels.jsonl"
    labels.write_text(json.dumps(_valid_row()) + "\n", encoding="utf-8")
    assert validate_labels_file(labels, inbox) == []


def test_validate_labels_rejects_bad_date_decimal_extra_key_and_missing_inbox(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    bad = _valid_row()
    bad["extra_key"] = 123
    bad["fields"]["invoice_date"] = "15/11/2026"
    bad["fields"]["grand_total"] = "BDT 23,000.00"
    labels = tmp_path / "bad.jsonl"
    labels.write_text(json.dumps(bad) + "\n", encoding="utf-8")

    errs = validate_labels_file(labels, inbox)
    assert any("unexpected top-level keys" in e for e in errs)

    del bad["extra_key"]
    labels.write_text(json.dumps(bad) + "\n", encoding="utf-8")
    errs2 = validate_labels_file(labels, inbox)
    assert any("not found" in e for e in errs2)
    assert any("invalid ISO date" in e for e in errs2)
    assert any("plain decimal" in e for e in errs2)
