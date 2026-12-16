"""Offline replay tests on the 6 saved synthetic InvoiceRaw outputs from the 6-doc live run."""

import json
from pathlib import Path

import pytest

from app.extraction.normalize import normalize_invoice
from app.extraction.schema_llm import InvoiceRaw
from app.reading.digital_pdf import read_digital_pdf
from app.rules.packs.bd_vat import BDVatPack
from app.rules.registry import RuleContext
from app.rules.runner import validate_invoice

DOCINT_ROOT = Path(__file__).resolve().parents[3]
FIXTURES_DIR = DOCINT_ROOT / "backend" / "tests" / "fixtures" / "live_raw"
SAMPLES_DIR = DOCINT_ROOT / "data" / "samples"


@pytest.mark.parametrize("prefix", ["live_6doc", "live_6doc_rerun"])
@pytest.mark.parametrize(
    ("sample_id", "expected_rules"),
    [
        ("S05", set()),
        ("S06", set()),
        ("S14", set()),
        ("S16", {"B01"}),
        ("S17", {"B02"}),
        ("S18", {"B03"}),
    ],
)
def test_live_raw_replay_rules(prefix: str, sample_id: str, expected_rules: set[str]):
    raw_data = json.loads((FIXTURES_DIR / f"{prefix}_{sample_id}_raw.json").read_text(encoding="utf-8"))
    raw = InvoiceRaw.model_validate(raw_data)
    ocr = read_digital_pdf(SAMPLES_DIR / f"{sample_id}.pdf")
    norm = normalize_invoice(raw, jurisdiction="BD-VAT")
    ctx = RuleContext(
        jurisdiction="BD-VAT",
        norm_flags=norm.flags,
        ocr_text="\n".join(ln.text for ln in ocr.lines),
    )
    issues = validate_invoice(norm.invoice, ctx, BDVatPack())
    assert {i.rule_id for i in issues} == expected_rules


def test_live_raw_replay_eval_gate_passes_rule_detection(tmp_path):
    import sys

    evals_dir = DOCINT_ROOT / "backend" / "evals"
    if str(evals_dir) not in sys.path:
        sys.path.insert(0, str(evals_dir))
    from gate import check_accuracy_gate
    from run_eval import load, score

    golden = load(evals_dir / "datasets" / "golden_v0.jsonl")
    targets = ("S05", "S06", "S14", "S16", "S17", "S18")
    subset_golden = {k: golden[k] for k in targets}
    preds = {}
    for sid in targets:
        raw_data = json.loads((FIXTURES_DIR / f"live_6doc_{sid}_raw.json").read_text(encoding="utf-8"))
        raw = InvoiceRaw.model_validate(raw_data)
        ocr = read_digital_pdf(SAMPLES_DIR / f"{sid}.pdf")
        norm = normalize_invoice(raw, jurisdiction="BD-VAT")
        ctx = RuleContext(
            jurisdiction="BD-VAT",
            norm_flags=norm.flags,
            ocr_text="\n".join(ln.text for ln in ocr.lines),
        )
        issues = validate_invoice(norm.invoice, ctx, BDVatPack())
        inv = norm.invoice
        preds[sid] = {
            "id": sid,
            "fields": {
                "supplier_name": inv.supplier_name,
                "supplier_tax_id": inv.supplier_tax_id,
                "invoice_number": inv.invoice_number,
                "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
                "currency": inv.currency,
                "grand_total": f"{inv.grand_total:.2f}" if inv.grand_total is not None else None,
            },
            "subtotal": f"{inv.subtotal:.2f}" if inv.subtotal is not None else None,
            "tax_lines": [
                {
                    "label": t.label,
                    "rate": str(t.rate) if t.rate is not None else None,
                    "amount": f"{t.amount:.2f}",
                }
                for t in inv.tax_lines
            ],
            "line_items": [
                {
                    "description": it.description,
                    "amount": f"{it.amount:.2f}" if it.amount is not None else None,
                }
                for it in inv.line_items
            ],
            "fired_rules": sorted({i.rule_id for i in issues}),
            "flagged": [],
        }

    report = score(subset_golden, preds)
    assert report["rule_detection"] == {
        "score": "6/6 (100.0%)",
        "evaluated_docs": 6,
        "misses": {},
        "extras": {},
    }

    g_path = tmp_path / "golden_6.jsonl"
    p_path = tmp_path / "preds_6.jsonl"
    g_path.write_text("\n".join(json.dumps(r) for r in subset_golden.values()) + "\n", encoding="utf-8")
    p_path.write_text("\n".join(json.dumps(r) for r in preds.values()) + "\n", encoding="utf-8")
    passed, acc, _ = check_accuracy_gate(g_path, p_path, min_critical_accuracy=1.0)
    assert passed is True and acc == 1.0
