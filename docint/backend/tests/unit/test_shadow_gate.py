"""Unit tests for the M9.4 shadow auto-approval gate."""

from app.shadow_gate import AUTO_APPROVE_MIN_CHECKS, evaluate_shadow_auto_approval


def _clean_record(idx: int, *, errors: int = 0, decision: str = "approve") -> dict:
    return {
        "document_id": f"doc-{idx}",
        "verdict": {"flags": [], "hard": False, "needs_approver": False},
        "human_decision": decision,
        "critical_field_errors": errors,
    }


def test_shadow_gate_requires_600_zero_error_would_be_auto_approvals():
    # 599 clean checks -> still blocked
    r_599 = evaluate_shadow_auto_approval([_clean_record(i) for i in range(599)])
    assert r_599.would_auto_approve_count == 599
    assert r_599.gate_passed is False

    # 600 clean checks -> gate passes (<0.5% at 95% confidence)
    r_600 = evaluate_shadow_auto_approval([_clean_record(i) for i in range(AUTO_APPROVE_MIN_CHECKS)])
    assert r_600.would_auto_approve_count == 600
    assert r_600.error_count == 0
    assert r_600.upper_bound_95 is not None and r_600.upper_bound_95 < 0.005
    assert r_600.gate_passed is True

    # 1 critical error blocks the gate
    r_err = evaluate_shadow_auto_approval(
        [_clean_record(i) for i in range(599)] + [_clean_record(599, errors=1)]
    )
    assert r_err.error_count == 1
    assert r_err.gate_passed is False

    # Flagged documents do not count toward would-be auto-approvals
    flagged = {
        "document_id": "flagged-1",
        "verdict": {"flags": ["V09"], "hard": True, "needs_approver": False},
        "human_decision": "reject",
        "critical_field_errors": 1,
    }
    r_with_flagged = evaluate_shadow_auto_approval(
        [_clean_record(i) for i in range(600)] + [flagged]
    )
    assert r_with_flagged.total_reviewed == 601
    assert r_with_flagged.would_auto_approve_count == 600
    assert r_with_flagged.error_count == 0
    assert r_with_flagged.gate_passed is True
