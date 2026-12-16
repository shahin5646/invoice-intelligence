import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "data"), str(ROOT / "backend" / "evals")]

from make_samples import CASES, build  # noqa: E402
from run_eval import load, score  # noqa: E402

from app.rules.gstin import gstin_valid  # noqa: E402

GOLDEN = ROOT / "backend" / "evals" / "datasets" / "golden_v0.jsonl"


def test_golden_file_matches_generator():
    assert load(GOLDEN) == {c[0]: build(c)[1] for c in CASES}


def test_synthetic_gstins_are_valid_except_the_planted_one():
    for row in load(GOLDEN).values():
        tax_id = row["fields"]["supplier_tax_id"]
        if tax_id and len(tax_id) == 15:
            assert gstin_valid(tax_id) is (row["scenario"] != "bad_gstin"), row["id"]


def test_perfect_predictions_score_full_marks():
    golden = load(GOLDEN)
    result = score(golden, golden)
    assert result["line_item_f1"] == 1.0 and result["wrong_among_unflagged"].startswith("0/")
    assert result["tax_total"] == "18/18 (100.0%)"
    assert result["subtotal"] == "3/3 (100.0%)"
    assert result["subtotal_printed"] == 3
    assert result["arithmetic_consistency"] == "18/18 (100.0%)"
    assert result["tax_total_no_data"] == 0


def test_tax_total_consistency_catches_mismatch():
    golden = load(GOLDEN)
    bad_tax = {
        **golden["S05"],
        "subtotal": "20000.00",
        "tax_lines": [{"label": "VAT", "rate": "15", "amount": "0.00"}],
    }
    result = score({"S05": golden["S05"]}, {"S05": bad_tax})
    assert result["tax_total"] == "0/1 (0.0%)"
    assert result["subtotal_printed"] == 1
    assert result["arithmetic_consistency"] == "0/1 (0.0%)"


def test_subtotal_scored_only_when_subtotal_printed():
    golden = load(GOLDEN)
    printed_truth = {**golden["S05"], "subtotal_printed": True}
    result = score({"S05": printed_truth}, {"S05": printed_truth})
    assert result["subtotal_printed"] == 1
    assert result["subtotal"] == "1/1 (100.0%)"


def test_save_raw_eval_output_guard(tmp_path):
    import pytest
    from raw_store import PRIVATE_DIR, RESULTS_DIR, save_raw_eval_output

    syn_out = RESULTS_DIR / "_test_raw_guard_synthetic.json"
    try:
        saved = save_raw_eval_output({"id": "S05"}, syn_out, synthetic=True)
        assert saved.is_file()
    finally:
        if syn_out.exists():
            syn_out.unlink()

    with pytest.raises(PermissionError, match="evals/private/"):
        save_raw_eval_output({"id": "real-1"}, RESULTS_DIR / "leak.json", synthetic=False)

    with pytest.raises(PermissionError, match="evals/private/"):
        save_raw_eval_output({"id": "real-1"}, tmp_path / "leak.json", synthetic=False)

    priv_out = PRIVATE_DIR / "_test_raw_guard_private.json"
    try:
        saved_priv = save_raw_eval_output({"id": "real-1"}, priv_out, synthetic=False)
        assert saved_priv.is_file()
    finally:
        if priv_out.exists():
            priv_out.unlink()


def test_tax_total_fails_when_prediction_missing_tax_lines():
    golden = load(GOLDEN)
    no_tax = {k: v for k, v in golden["S05"].items() if k != "tax_lines"}
    result = score({"S05": golden["S05"]}, {"S05": no_tax})
    assert result["tax_total"] == "0/1 (0.0%)"
    assert result["arithmetic_consistency"] == "0/1 (0.0%)"


def test_tax_total_reports_no_tax_data_separately():
    golden = load(GOLDEN)
    truth_no_tax = {k: v for k, v in golden["S05"].items() if k != "tax_lines"}
    result = score({"S05": truth_no_tax}, {"S05": truth_no_tax})
    assert result["tax_total"] == "0/0"
    assert result["tax_total_no_data"] == 1


def test_unflagged_errors_and_missing_documents_are_counted():
    golden = load(GOLDEN)
    wrong = {**golden["S01"], "fields": {**golden["S01"]["fields"], "grand_total": "0.00"}}
    result = score(golden, {"S01": wrong})
    assert result["missing_predictions"] == 17
    assert result["wrong_among_unflagged"].startswith("1/6")
