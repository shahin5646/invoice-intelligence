"""Offline validator for hand-labelled JSONL files in evals/private/ (zero API calls)."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

_TOP_KEYS = frozenset({
    "id",
    "file",
    "scenario",
    "synthetic",
    "expected_rules",
    "fields",
    "subtotal",
    "subtotal_printed",
    "tax_lines",
    "line_items",
})
_FIELD_KEYS = frozenset({
    "supplier_name",
    "supplier_tax_id",
    "invoice_number",
    "invoice_date",
    "currency",
    "grand_total",
})
_TAX_LINE_KEYS = frozenset({"label", "rate", "amount"})
_LINE_ITEM_KEYS = frozenset({"description", "amount"})
_PLAIN_DEC_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
_ISO_CURR_RE = re.compile(r"^[A-Z]{3}$")


def _check_decimal(val: object, label: str, errors: list[str]) -> None:
    if not isinstance(val, str) or not _PLAIN_DEC_RE.fullmatch(val):
        errors.append(f"{label}: expected plain decimal string, got {val!r}")
        return
    try:
        Decimal(val)
    except InvalidOperation:
        errors.append(f"{label}: invalid decimal {val!r}")


def validate_labels_file(labels_path: Path, inbox_dir: Path) -> list[str]:
    """Validate JSONL labels against schema, formats, and files in `inbox_dir`."""
    errors: list[str] = []
    if not labels_path.is_file():
        return [f"Labels file not found: {labels_path}"]
    if not inbox_dir.is_dir():
        return [f"Inbox directory not found: {inbox_dir}"]

    seen_ids: set[str] = set()
    lines = labels_path.read_text(encoding="utf-8").splitlines()
    if not any(ln.strip() for ln in lines):
        return [f"Labels file is empty: {labels_path}"]

    for lineno, raw_line in enumerate(lines, 1):
        if not raw_line.strip():
            continue
        prefix = f"line {lineno}"
        try:
            row = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            errors.append(f"{prefix}: invalid JSON ({exc.msg})")
            continue
        if not isinstance(row, dict):
            errors.append(f"{prefix}: row must be a JSON object")
            continue

        keys = set(row.keys())
        if missing := sorted(_TOP_KEYS - keys):
            errors.append(f"{prefix}: missing top-level keys {missing}")
        if extra := sorted(keys - _TOP_KEYS):
            errors.append(f"{prefix}: unexpected top-level keys {extra}")
        if missing or extra:
            continue

        doc_id = row["id"]
        if not isinstance(doc_id, str) or not doc_id.strip():
            errors.append(f"{prefix}: id must be a non-empty string")
        elif doc_id in seen_ids:
            errors.append(f"{prefix}: duplicate id {doc_id!r}")
        else:
            seen_ids.add(doc_id)

        fname = row["file"]
        if not isinstance(fname, str) or not fname.strip():
            errors.append(f"{prefix}: file must be a non-empty string")
        else:
            target_file = inbox_dir / fname
            if not target_file.is_file():
                errors.append(f"{prefix}: file {fname!r} not found in {inbox_dir}")
            elif isinstance(doc_id, str) and doc_id != Path(fname).stem:
                errors.append(f"{prefix}: id {doc_id!r} must match file stem {Path(fname).stem!r}")

        if not isinstance(row["synthetic"], bool):
            errors.append(f"{prefix}: synthetic must be bool")
        if not isinstance(row["subtotal_printed"], bool):
            errors.append(f"{prefix}: subtotal_printed must be bool")
        if not isinstance(row["expected_rules"], list) or not all(
            isinstance(r, str) for r in row["expected_rules"]
        ):
            errors.append(f"{prefix}: expected_rules must be a list of strings")

        fields = row["fields"]
        if not isinstance(fields, dict):
            errors.append(f"{prefix}: fields must be an object")
        else:
            fkeys = set(fields.keys())
            if fmiss := sorted(_FIELD_KEYS - fkeys):
                errors.append(f"{prefix}: missing fields keys {fmiss}")
            if fextra := sorted(fkeys - _FIELD_KEYS):
                errors.append(f"{prefix}: unexpected fields keys {fextra}")
            if not fmiss and not fextra:
                if not isinstance(fields["supplier_name"], str) or not fields["supplier_name"].strip():
                    errors.append(f"{prefix}: fields.supplier_name must be a non-empty string")
                inv_date = fields["invoice_date"]
                if not isinstance(inv_date, str):
                    errors.append(f"{prefix}: fields.invoice_date must be ISO YYYY-MM-DD string")
                else:
                    try:
                        date.fromisoformat(inv_date)
                    except ValueError:
                        errors.append(f"{prefix}: fields.invoice_date invalid ISO date {inv_date!r}")
                curr = fields["currency"]
                if not isinstance(curr, str) or not _ISO_CURR_RE.fullmatch(curr):
                    errors.append(f"{prefix}: fields.currency must be 3-letter ISO code, got {curr!r}")
                _check_decimal(fields["grand_total"], f"{prefix}: fields.grand_total", errors)

        if row["subtotal"] is not None:
            _check_decimal(row["subtotal"], f"{prefix}: subtotal", errors)

        if not isinstance(row["tax_lines"], list):
            errors.append(f"{prefix}: tax_lines must be a list")
        else:
            for ti, tl in enumerate(row["tax_lines"]):
                if not isinstance(tl, dict) or set(tl.keys()) != _TAX_LINE_KEYS:
                    errors.append(f"{prefix}: tax_lines[{ti}] must have exact keys {sorted(_TAX_LINE_KEYS)}")
                    continue
                if tl["rate"] is not None:
                    _check_decimal(tl["rate"], f"{prefix}: tax_lines[{ti}].rate", errors)
                _check_decimal(tl["amount"], f"{prefix}: tax_lines[{ti}].amount", errors)

        if not isinstance(row["line_items"], list):
            errors.append(f"{prefix}: line_items must be a list")
        else:
            for li, it in enumerate(row["line_items"]):
                if not isinstance(it, dict) or set(it.keys()) != _LINE_ITEM_KEYS:
                    errors.append(
                        f"{prefix}: line_items[{li}] must have exact keys {sorted(_LINE_ITEM_KEYS)}"
                    )
                    continue
                _check_decimal(it["amount"], f"{prefix}: line_items[{li}].amount", errors)

    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description="Validate real-invoice labels offline (no API calls).")
    ap.add_argument("--labels", type=Path, required=True)
    ap.add_argument("--inbox", type=Path, required=True)
    args = ap.parse_args()

    errs = validate_labels_file(args.labels, args.inbox)
    if errs:
        for err in errs:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print(f"VALID: {args.labels}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
