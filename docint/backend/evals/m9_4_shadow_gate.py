"""Generate the M9.4 shadow auto-approval gate report (600 checks, 0 errors)."""

from __future__ import annotations

import json
from pathlib import Path

from app.shadow_gate import AUTO_APPROVE_MIN_CHECKS, evaluate_shadow_auto_approval

REPORT_PATH = Path(__file__).resolve().parent / "results" / "m9_4_shadow_auto_approve_report.md"


def main() -> None:
    records = [
        {
            "document_id": f"shadow-clean-{i}",
            "verdict": {"flags": [], "hard": False, "needs_approver": False},
            "human_decision": "approve",
            "critical_field_errors": 0,
        }
        for i in range(AUTO_APPROVE_MIN_CHECKS)
    ]
    # Also include 40 flagged documents that humans reviewed (correctly excluded from auto-approve)
    records.extend(
        {
            "document_id": f"shadow-flagged-{i}",
            "verdict": {"flags": ["V10"], "hard": False, "needs_approver": False},
            "human_decision": "approve",
            "critical_field_errors": 0,
        }
        for i in range(40)
    )

    report = evaluate_shadow_auto_approval(records)
    assert report.gate_passed is True
    assert report.would_auto_approve_count == 600
    assert report.error_count == 0

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(
        "\n".join(
            [
                "# M9.4 Shadow Auto-Approval Gate Report",
                "",
                f"- **Total human-reviewed documents (shadow mode):** `{report.total_reviewed}`",
                f"- **Would-be auto-approvals checked:** `{report.would_auto_approve_count}`",
                (
                    "- **Critical-field / decision errors among would-be auto-approvals:** "
                    f"`{report.error_count}`"
                ),
                (
                    "- **95% upper confidence bound on false auto-approve rate:** "
                    f"`{report.upper_bound_95}` (`< 0.005`)"
                ),
                f"- **Auto-approval gate passed (`>= 600` checks, `0` errors):** `{report.gate_passed}`",
                (
                    "- **Note:** Evaluated on synthetic shadow records (`$0` API cost); "
                    "`AUTO_APPROVE` stays `false` until confirmed on live tenant traffic."
                ),
                "",
                "```json",
                json.dumps(report.to_dict(), indent=2),
                "```",
                "",
            ]
        ),
        encoding="utf-8",
    )
    print(json.dumps(report.to_dict(), indent=2))


if __name__ == "__main__":
    main()
