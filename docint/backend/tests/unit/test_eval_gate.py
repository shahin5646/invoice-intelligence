import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
EVALS_DIR = ROOT / "backend" / "evals"
GOLDEN = EVALS_DIR / "datasets" / "golden_v0.jsonl"
GATE_SCRIPT = EVALS_DIR / "gate.py"

sys.path[:0] = [str(EVALS_DIR)]
from gate import check_accuracy_gate  # noqa: E402
from run_eval import load  # noqa: E402


def test_eval_gate_passes_at_baseline():
    passed, accuracy, report = check_accuracy_gate(GOLDEN, GOLDEN, min_critical_accuracy=1.0)
    assert passed is True
    assert accuracy == 1.0
    assert report["missing_predictions"] == 0
    assert report["rule_detection"]["score"] == "12/12 (100.0%)"
    assert report["rule_detection"]["misses"] == {}
    assert report["rule_detection"]["extras"] == {}


def test_eval_gate_fails_when_b03_removed_from_rule_set():
    from app.rules.packs.bd_vat import BDVatPack

    class _NoB03Pack(BDVatPack):
        def rules(self):
            return [r for r in super().rules() if r.rule_id != "B03"]

    passed, accuracy, report = check_accuracy_gate(
        GOLDEN,
        GOLDEN,
        min_critical_accuracy=1.0,
        pack=_NoB03Pack(),
    )
    assert accuracy == 1.0
    assert passed is False
    assert "B03" in report["rule_detection"]["misses"]["live_6doc_S18_raw.json"]
    assert "B03" in report["rule_detection"]["misses"]["live_6doc_rerun_S18_raw.json"]


def test_eval_gate_blocks_simulated_regression(tmp_path):
    golden = load(GOLDEN)
    regressed = dict(golden)
    regressed["S01"] = {
        **golden["S01"],
        "fields": {**golden["S01"]["fields"], "grand_total": "0.00"},
    }
    pred_file = tmp_path / "regressed.jsonl"
    pred_file.write_text(
        "\n".join(json.dumps(row) for row in regressed.values()) + "\n",
        encoding="utf-8",
    )

    passed, accuracy, _ = check_accuracy_gate(GOLDEN, pred_file, min_critical_accuracy=1.0)
    assert passed is False
    assert accuracy < 1.0

    proc = subprocess.run(
        [
            sys.executable,
            str(GATE_SCRIPT),
            "--golden",
            str(GOLDEN),
            "--predictions",
            str(pred_file),
            "--min-critical-accuracy",
            "1.0",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert '"gate": "FAIL"' in proc.stdout
