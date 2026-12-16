"""Shared batch cleanliness and confidence assessment helpers."""

from __future__ import annotations

from typing import Any

# UNCALIBRATED: 0.85 threshold has not been calibrated against real labelled invoices.
LOW_CONFIDENCE_THRESHOLD = 0.85
CRITICAL_INVOICE_FIELDS = (
    "supplier_name",
    "supplier_tax_id",
    "invoice_number",
    "invoice_date",
    "currency",
    "grand_total",
)


def assess_batch_row(
    *,
    status: str,
    doc_type: str | None,
    jurisdiction: str = "GENERIC",
    data: dict[str, Any] | None,
    signals: dict[str, Any] | None,
    issues: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    from app.rules.core import missing_required_invoice_fields
    """Compute flag counts, lowest field confidence, duplicate status, and clean-row eligibility."""
    issue_list = list(issues or [])
    hard_count = sum(1 for i in issue_list if i.get("severity") == "hard")
    soft_count = sum(1 for i in issue_list if i.get("severity") == "soft")
    ne_count = sum(1 for i in issue_list if i.get("severity") == "not_evaluated")
    is_duplicate = any(i.get("rule_id") == "V14" for i in issue_list)

    sig = signals or {}
    sig_fields = sig.get("fields") if isinstance(sig.get("fields"), dict) else {}
    confidences: list[float] = []
    low_conf_flag = False
    for info in sig_fields.values():
        if not isinstance(info, dict):
            continue
        c = info.get("confidence")
        if isinstance(c, (int, float)):
            confidences.append(float(c))
        flags = info.get("flags") or []
        if "low_confidence" in flags:
            low_conf_flag = True

    top_conf = sig.get("confidence")
    if isinstance(top_conf, (int, float)):
        confidences.append(float(top_conf))

    lowest_conf = min(confidences) if confidences else None
    missing_confidence = lowest_conf is None
    below_confidence = low_conf_flag or (
        lowest_conf is not None and lowest_conf < LOW_CONFIDENCE_THRESHOLD
    )

    ext_data = data or {}
    no_data = not ext_data or any(i.get("rule_id") == "NO_DATA" for i in issue_list)
    missing_fields = missing_required_invoice_fields(ext_data, jurisdiction=jurisdiction)

    def _format_rule_reason(issue: dict[str, Any]) -> str:
        sev = str(issue.get("severity") or "hard")
        rid = str(issue.get("rule_id") or "rule")
        if sev == "not_evaluated":
            return f"not evaluated {rid}"
        if rid == "V21":
            fields = [str(f) for f in (issue.get("fields") or []) if f]
            if fields:
                return f"{sev} flag V21 (missing {', '.join(fields)})"
        return f"{sev} flag {rid}"

    def _pick_informative_issue() -> dict[str, Any] | None:
        non_v21_hard = [
            i
            for i in issue_list
            if i.get("severity") == "hard" and i.get("rule_id") not in ("V21", "V14", "NO_DATA")
        ]
        if non_v21_hard:
            return non_v21_hard[0]
        non_v21_soft = [
            i
            for i in issue_list
            if i.get("severity") == "soft" and i.get("rule_id") != "V21"
        ]
        if non_v21_soft:
            return non_v21_soft[0]
        v21_issues = [
            i
            for i in issue_list
            if i.get("rule_id") == "V21" and i.get("severity") in ("hard", "soft")
        ]
        if v21_issues:
            return v21_issues[0]
        ne_issues = [i for i in issue_list if i.get("severity") == "not_evaluated"]
        if ne_issues:
            return ne_issues[0]
        return None

    refusal_reason: str | None = None
    top_issue = _pick_informative_issue()
    if status != "NEEDS_REVIEW":
        refusal_reason = f"status is {status}"
    elif is_duplicate:
        refusal_reason = "duplicate invoice (V14)"
    elif no_data:
        refusal_reason = "no data extracted"
    elif top_issue is not None:
        refusal_reason = _format_rule_reason(top_issue)
    elif doc_type != "invoice":
        refusal_reason = f"not an invoice ({doc_type or 'unknown'})"
    elif missing_fields:
        refusal_reason = f"missing {missing_fields[0]}"
    elif missing_confidence:
        refusal_reason = "no confidence available"
    elif below_confidence:
        refusal_reason = "low confidence"

    return {
        "hard_flag_count": hard_count,
        "soft_flag_count": soft_count,
        "not_evaluated_flag_count": ne_count,
        "is_duplicate": is_duplicate,
        "lowest_field_confidence": lowest_conf,
        "is_clean": refusal_reason is None,
        "refusal_reason": refusal_reason,
    }
