"""CI evaluation accuracy gate. Exits non-zero if critical-field accuracy regresses."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from run_eval import CRITICAL, load, score

DOCINT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = DOCINT_ROOT / "backend" / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

DEFAULT_REPLAY_DIR = DOCINT_ROOT / "backend" / "tests" / "fixtures" / "live_raw"
DEFAULT_SAMPLES_DIR = DOCINT_ROOT / "data" / "samples"
_SAMPLE_ID_RE = re.compile(r"_(S\d+)_raw\.json$")


def parse_ratio(ratio_text: str) -> float:
    """Extract float accuracy from a formatted 'a/b (pct%)' string."""
    head = ratio_text.split(" ", 1)[0]
    num_s, den_s = head.split("/", 1)
    den = int(den_s)
    return int(num_s) / den if den else 0.0


def evaluate_replay_rules(
    golden: dict[str, dict],
    *,
    replay_dir: Path = DEFAULT_REPLAY_DIR,
    samples_dir: Path = DEFAULT_SAMPLES_DIR,
    pack=None,
) -> dict:
    """Run normalisation and rules over saved live_raw synthetic fixtures vs expected_rules."""
    from app.extraction.normalize import normalize_invoice
    from app.extraction.schema_llm import InvoiceRaw
    from app.reading.digital_pdf import read_digital_pdf
    from app.rules.packs.bd_vat import BDVatPack
    from app.rules.registry import RuleContext
    from app.rules.runner import validate_invoice

    active_pack = pack or BDVatPack()
    fixtures = sorted(replay_dir.glob("*_raw.json")) if replay_dir.is_dir() else []
    exact = 0
    misses: dict[str, list[str]] = {}
    extras: dict[str, list[str]] = {}

    for fx_path in fixtures:
        m = _SAMPLE_ID_RE.search(fx_path.name)
        if not m:
            continue
        sid = m.group(1)
        if sid not in golden:
            continue
        raw = InvoiceRaw.model_validate(json.loads(fx_path.read_text(encoding="utf-8")))
        norm = normalize_invoice(raw, jurisdiction="BD-VAT")
        ocr = read_digital_pdf(samples_dir / f"{sid}.pdf")
        ctx = RuleContext(
            jurisdiction="BD-VAT",
            norm_flags=norm.flags,
            ocr_text="\n".join(ln.text for ln in ocr.lines),
        )
        fired = {i.rule_id for i in validate_invoice(norm.invoice, ctx, active_pack)}
        expected = set(golden[sid].get("expected_rules") or [])
        if fired == expected:
            exact += 1
        if miss := sorted(expected - fired):
            misses[fx_path.name] = miss
        if extra := sorted(fired - expected):
            extras[fx_path.name] = extra

    total = len(fixtures)
    pct = f" ({exact / total:.1%})" if total else ""
    return {
        "score": f"{exact}/{total}{pct}",
        "evaluated_docs": total,
        "misses": misses,
        "extras": extras,
    }


def check_accuracy_gate(
    golden_path: Path,
    predictions_path: Path,
    *,
    min_critical_accuracy: float = 1.0,
    replay_dir: Path = DEFAULT_REPLAY_DIR,
    samples_dir: Path = DEFAULT_SAMPLES_DIR,
    pack=None,
) -> tuple[bool, float, dict]:
    golden = load(golden_path)
    predictions = load(predictions_path)
    report = score(golden, predictions)
    if (report.get("rule_detection") or {}).get("evaluated_docs", 0) == 0 and replay_dir.is_dir():
        report["rule_detection"] = evaluate_replay_rules(
            golden,
            replay_dir=replay_dir,
            samples_dir=samples_dir,
            pack=pack,
        )
    accuracy = parse_ratio(report["critical_fields"])
    rule_det = report.get("rule_detection") or {}
    rules_ok = True
    if rule_det.get("evaluated_docs", 0) > 0:
        rules_ok = (
            parse_ratio(rule_det["score"]) >= 1.0
            and not rule_det.get("misses")
            and not rule_det.get("extras")
        )
    passed = report["missing_predictions"] == 0 and accuracy >= min_critical_accuracy and rules_ok
    return passed, accuracy, report


def main() -> int:
    ap = argparse.ArgumentParser(description="Enforce minimum critical-field accuracy in CI.")
    ap.add_argument("--golden", type=Path, required=True)
    ap.add_argument("--predictions", type=Path, required=True)
    ap.add_argument("--min-critical-accuracy", type=float, default=1.0)
    args = ap.parse_args()

    passed, accuracy, report = check_accuracy_gate(
        args.golden,
        args.predictions,
        min_critical_accuracy=args.min_critical_accuracy,
    )
    summary = {
        "gate": "PASS" if passed else "FAIL",
        "critical_fields": CRITICAL,
        "critical_accuracy": round(accuracy, 4),
        "min_critical_accuracy": args.min_critical_accuracy,
        "missing_predictions": report["missing_predictions"],
        "report": report,
    }
    print(json.dumps(summary, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
