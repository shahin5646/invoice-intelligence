"""Shadow auto-approval gate evaluation (architecture.md §15.1, M9.4)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any

AUTO_APPROVE_MIN_CHECKS = 600


@dataclass(frozen=True)
class ShadowGateReport:
    total_reviewed: int
    would_auto_approve_count: int
    error_count: int
    upper_bound_95: float | None
    gate_passed: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def would_auto_approve(verdict: dict[str, Any]) -> bool:
    """Return True only when a document has zero flags, no hard failures, and no L2 escalation."""
    return (
        not bool(verdict.get("hard"))
        and not bool(verdict.get("needs_approver"))
        and len(verdict.get("flags") or ()) == 0
    )


def evaluate_shadow_auto_approval(
    records: Sequence[dict[str, Any]],
    *,
    min_checks: int = AUTO_APPROVE_MIN_CHECKS,
) -> ShadowGateReport:
    """Evaluate shadow auto-approval records while humans still review every document."""
    would_count = 0
    errors = 0
    for rec in records:
        if not would_auto_approve(rec.get("verdict") or {}):
            continue
        would_count += 1
        if rec.get("human_decision") != "approve" or int(rec.get("critical_field_errors") or 0) > 0:
            errors += 1

    # Rule of three / exact 95% Clopper-Pearson upper bound for k=0 errors: 1 - 0.05**(1/n)
    upper_95 = round(1.0 - (0.05 ** (1.0 / would_count)), 6) if (would_count > 0 and errors == 0) else None
    passed = would_count >= min_checks and errors == 0
    return ShadowGateReport(
        total_reviewed=len(records),
        would_auto_approve_count=would_count,
        error_count=errors,
        upper_bound_95=upper_95,
        gate_passed=passed,
    )
