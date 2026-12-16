"""Score predictions against a golden file. Standard library only.

    python backend/evals/run_eval.py --golden datasets/golden_v0.jsonl --predictions results/run.jsonl

A prediction row: {"id": "S01", "fields": {...}, "line_items": [...], "flagged": ["grand_total"]}
Values must already be normalised (ISO date, plain decimal string, ISO currency code).
A document missing from the predictions counts as wrong, never as skipped.
"""
import argparse
import json
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

CRITICAL = ["supplier_tax_id", "invoice_number", "invoice_date", "currency", "grand_total"]


def _dec(val: object) -> Decimal:
    if val is None or val == "":
        return Decimal("0")
    try:
        return Decimal(str(val))
    except InvalidOperation:
        return Decimal("0")


def _totals(row: dict) -> tuple[Decimal, Decimal | None, Decimal]:
    fields = row.get("fields") or {}
    line_sum = sum((_dec(it.get("amount")) for it in row.get("line_items", [])), Decimal("0"))
    raw_sub = row.get("subtotal") if row.get("subtotal") is not None else fields.get("subtotal")
    subtotal = _dec(raw_sub) if raw_sub is not None else line_sum
    grand = _dec(fields.get("grand_total"))
    tax_lines = row.get("tax_lines")
    if tax_lines is None:
        return subtotal, None, grand
    tax_total = sum((_dec(t.get("amount")) for t in tax_lines), Decimal("0"))
    return subtotal, tax_total, grand


def load(path: Path) -> dict[str, dict]:
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return {r["id"]: r for r in rows}


def score(golden: dict, predictions: dict) -> dict:
    correct, total, counts = Counter(), Counter(), Counter()
    rule_misses: dict[str, list[str]] = {}
    rule_extras: dict[str, list[str]] = {}
    for doc_id, truth in golden.items():
        pred = predictions.get(doc_id)
        flagged = set(pred.get("flagged", [])) if pred else set()
        for name, expected in truth["fields"].items():
            right = pred is not None and pred["fields"].get(name) == expected
            total[name] += 1
            correct[name] += right
            counts["fields"] += 1
            counts["flagged"] += name in flagged
            if pred is not None and name not in flagged:
                counts["unflagged"] += 1
                counts["unflagged_wrong"] += not right
        want = Counter((i["description"], i["amount"]) for i in truth["line_items"])
        got = Counter((i["description"], i["amount"]) for i in (pred or {}).get("line_items", []))
        counts["lines_hit"] += sum((want & got).values())
        counts["lines_true"] += sum(want.values())
        counts["lines_pred"] += sum(got.values())

        truth_sub, truth_tax, truth_grand = _totals(truth)
        subtotal_printed = bool(truth.get("subtotal_printed", False))
        if subtotal_printed:
            counts["subtotal_printed"] += 1
        if truth_tax is None:
            counts["tax_total_no_data"] += 1
        else:
            counts["tax_eval_total"] += 1
            if pred is not None:
                pred_sub, pred_tax, pred_grand = _totals(pred)
                if pred_tax is not None and pred_tax == truth_tax:
                    counts["tax_total_ok"] += 1
                if subtotal_printed and pred_sub == truth_sub:
                    counts["subtotal_ok"] += 1
                if (
                    pred_tax is not None
                    and (pred_sub + pred_tax - pred_grand) == (truth_sub + truth_tax - truth_grand)
                ):
                    counts["arith_ok"] += 1

        if pred is not None and "fired_rules" in pred:
            counts["rule_docs"] += 1
            want_rules = set(truth.get("expected_rules") or [])
            got_rules = set(pred["fired_rules"] or [])
            if want_rules == got_rules:
                counts["rule_exact"] += 1
            if misses := sorted(want_rules - got_rules):
                rule_misses[doc_id] = misses
            if extras := sorted(got_rules - want_rules):
                rule_extras[doc_id] = extras

    def ratio(a, b):
        return f"{a}/{b}" + (f" ({a / b:.1%})" if b else "")

    denom = counts["lines_true"] + counts["lines_pred"]
    return {
        "documents": len(golden),
        "missing_predictions": len(set(golden) - set(predictions)),
        "per_field": {n: ratio(correct[n], total[n]) for n in total},
        "critical_fields": ratio(sum(correct[n] for n in CRITICAL), sum(total[n] for n in CRITICAL)),
        "tax_total": ratio(counts["tax_total_ok"], counts["tax_eval_total"]),
        "subtotal": ratio(counts["subtotal_ok"], counts["subtotal_printed"]),
        "subtotal_printed": counts["subtotal_printed"],
        "arithmetic_consistency": ratio(counts["arith_ok"], counts["tax_eval_total"]),
        "tax_total_no_data": counts["tax_total_no_data"],
        "line_item_f1": round(2 * counts["lines_hit"] / denom, 4) if denom else None,
        "share_flagged": ratio(counts["flagged"], counts["fields"]),
        "wrong_among_unflagged": ratio(counts["unflagged_wrong"], counts["unflagged"]),
        "rule_detection": {
            "score": ratio(counts["rule_exact"], counts["rule_docs"]),
            "evaluated_docs": counts["rule_docs"],
            "misses": rule_misses,
            "extras": rule_extras,
        },
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--golden", type=Path, required=True)
    ap.add_argument("--predictions", type=Path, required=True)
    args = ap.parse_args()
    print(json.dumps(score(load(args.golden), load(args.predictions)), indent=2))
