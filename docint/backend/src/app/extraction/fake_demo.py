"""Demo-only fake model matching ONLY the 18 synthetic samples in golden_v0.jsonl."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.extraction.schema_llm import FieldRef, InvoiceRaw, LineItemRaw, TaxLineRaw
from app.money.parsing import in_evidence

_DEFAULT_GOLDEN = Path(__file__).resolve().parents[3] / "evals" / "datasets" / "golden_v0.jsonl"
_DOC_TAG_RE = re.compile(r"<untrusted_document>\s*(.*?)\s*</untrusted_document>", re.DOTALL)
_LINE_RE = re.compile(r"^(p\d+\.\d+)\s+(.*)$")
_TAX_LINE_RE = re.compile(
    r"\b(VAT|CGST|SGST|IGST|SD)\s+(\d+(?:\.\d+)?)\s*%\s*:\s*([\d,]+(?:\.\d+)?)",
    re.IGNORECASE,
)


class DemoUnsupportedDocumentError(RuntimeError):
    """Raised in demo mode when an uploaded file is not one of the 18 synthetic samples."""


def _load_samples(golden_path: Path | None = None) -> dict[str, dict[str, Any]]:
    path = golden_path or _DEFAULT_GOLDEN
    if not path.is_file():
        return {}
    rows = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return {r["id"]: r for r in rows}


def _find_evidence(lines: list[tuple[str, str]], value: str | None) -> list[str]:
    if not value:
        return []
    sval = str(value).strip()
    for line_id, text in lines:
        if in_evidence(sval, [text]):
            return [line_id]
    return []


def _find_date_ref(lines: list[tuple[str, str]], iso_val: str | None) -> FieldRef:
    if not iso_val:
        return FieldRef()
    sval = str(iso_val).strip()
    ev = _find_evidence(lines, sval)
    if ev:
        return FieldRef(value=sval, evidence=ev)
    try:
        from datetime import date

        dt = date.fromisoformat(sval)
        for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d %b %Y", "%d %B %Y"):
            cand = dt.strftime(fmt)
            ev2 = _find_evidence(lines, cand)
            if ev2:
                return FieldRef(value=cand, evidence=ev2)
    except ValueError:
        pass
    return FieldRef()


def _to_invoice_raw(sample: dict[str, Any], numbered_text: str) -> InvoiceRaw:
    lines: list[tuple[str, str]] = []
    for raw_line in numbered_text.splitlines():
        if m := _LINE_RE.match(raw_line.strip()):
            lines.append((m.group(1), m.group(2)))

    f = sample["fields"]

    def ref(val: Any) -> FieldRef:
        if val is None or val == "":
            return FieldRef()
        sval = str(val).strip()
        ev = _find_evidence(lines, sval)
        if ev:
            return FieldRef(value=sval, evidence=ev)
        try:
            d = Decimal(sval.replace(",", ""))
            for cand in (f"{d:,.2f}", f"{d:.2f}", f"{d:f}".rstrip("0").rstrip(".")):
                if cand:
                    ev2 = _find_evidence(lines, cand)
                    if ev2:
                        return FieldRef(value=cand, evidence=ev2)
        except Exception:
            pass
        return FieldRef()

    line_items = [
        LineItemRaw(
            description=ref(it.get("description")),
            item_code=FieldRef(),
            quantity=ref(it.get("quantity")),
            rate=ref(it.get("rate")),
            discount=FieldRef(),
            taxable_value=ref(it.get("amount")),
            tax_rate=FieldRef(),
            amount=ref(it.get("amount")),
        )
        for it in sample.get("line_items", [])
    ]
    tax_lines = [
        TaxLineRaw(
            label=ref(tx.get("label")),
            rate=ref(tx.get("rate")),
            amount=ref(tx.get("amount")),
        )
        for tx in sample.get("tax_lines", [])
    ]
    if not tax_lines:
        for line_id, text in lines:
            if tm := _TAX_LINE_RE.search(text):
                amt = tm.group(3).replace(",", "")
                tax_lines.append(
                    TaxLineRaw(
                        label=FieldRef(value=tm.group(1).upper(), evidence=[line_id]),
                        rate=FieldRef(value=tm.group(2), evidence=[line_id]),
                        amount=FieldRef(value=amt, evidence=[line_id]),
                    )
                )

    subtotal_val = f.get("subtotal")
    if subtotal_val is None and sample.get("line_items"):
        subtotal_sum = sum(
            (Decimal(str(it["amount"]).replace(",", "")) for it in sample["line_items"] if it.get("amount")),
            Decimal("0"),
        )
        subtotal_val = f"{subtotal_sum:.2f}"

    return InvoiceRaw(
        document_kind=FieldRef(),
        supplier_name=ref(f.get("supplier_name")),
        supplier_tax_id=ref(f.get("supplier_tax_id")),
        supplier_pan=FieldRef(),
        buyer_name=ref(f.get("buyer_name")),
        buyer_tax_id=ref(f.get("buyer_tax_id")),
        invoice_number=ref(f.get("invoice_number")),
        invoice_date=_find_date_ref(lines, f.get("invoice_date")),
        due_date=FieldRef(),
        place_of_supply=FieldRef(),
        reverse_charge=FieldRef(),
        currency=ref(f.get("currency")),
        secondary_currency=FieldRef(),
        exchange_rate=FieldRef(),
        line_items=line_items,
        subtotal=ref(subtotal_val),
        discount_total=FieldRef(),
        other_charges=FieldRef(),
        tax_lines=tax_lines,
        round_off=FieldRef(),
        grand_total=ref(f.get("grand_total")),
        amount_in_words=FieldRef(),
        bank_account=FieldRef(),
    )


class FakeDemoChatModel:
    """Fake structured-output chat model accepting ONLY the 18 synthetic samples."""

    def __init__(self, golden_path: Path | None = None) -> None:
        self._samples = _load_samples(golden_path)

    def with_structured_output(self, schema: Any, **kwargs: Any):
        samples = self._samples

        class _Bound:
            async def ainvoke(self, messages: list[tuple[str, str]]) -> dict[str, Any]:
                user_text = messages[-1][1] if messages else ""
                m = _DOC_TAG_RE.search(user_text)
                doc_text = m.group(1) if m else user_text

                matched: dict[str, Any] | None = None
                doc_low = doc_text.lower()
                for row in samples.values():
                    inv_no = str(row["fields"].get("invoice_number") or "").lower()
                    sup_name = str(row["fields"].get("supplier_name") or "").lower()
                    if sup_name and sup_name in doc_low and (not inv_no or inv_no in doc_low):
                        matched = row
                        break

                if matched is None:
                    raise DemoUnsupportedDocumentError("demo supports the sample files only")

                return {
                    "parsed": _to_invoice_raw(matched, doc_text),
                    "raw": None,
                    "parsing_error": None,
                }

        return _Bound()
