"""Guard for saving raw InvoiceRaw eval outputs (synthetic -> results/, real -> private/ only)."""

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

EVALS_DIR = Path(__file__).resolve().parent
RESULTS_DIR = EVALS_DIR / "results"
PRIVATE_DIR = EVALS_DIR / "private"


def save_raw_eval_output(
    raw: BaseModel | dict[str, Any],
    out_path: Path,
    *,
    synthetic: bool,
) -> Path:
    """Save raw InvoiceRaw model output.

    Real-document raw outputs may ONLY be written inside gitignored `evals/private/`.
    Synthetic eval raw outputs may be written to `evals/results/`.
    """
    resolved = out_path.resolve()
    if not synthetic and not resolved.is_relative_to(PRIVATE_DIR.resolve()):
        raise PermissionError(
            "Raw model output for real documents may only be saved inside evals/private/"
        )
    resolved.parent.mkdir(parents=True, exist_ok=True)
    payload = raw.model_dump_json(indent=2) if isinstance(raw, BaseModel) else json.dumps(raw, indent=2)
    resolved.write_text(payload + "\n", encoding="utf-8")
    return resolved
