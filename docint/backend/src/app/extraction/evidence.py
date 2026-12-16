"""Per-field evidence verification against OCR/text-layer lines."""
from dataclasses import dataclass

from app.extraction.schema_llm import FieldRef, InvoiceRaw
from app.money.parsing import in_evidence
from app.reading.types import OcrDoc, OcrLine

SCALAR_FIELDS = (
    "document_kind",
    "supplier_name",
    "supplier_tax_id",
    "supplier_pan",
    "buyer_name",
    "buyer_tax_id",
    "invoice_number",
    "invoice_date",
    "due_date",
    "place_of_supply",
    "reverse_charge",
    "currency",
    "secondary_currency",
    "exchange_rate",
    "subtotal",
    "discount_total",
    "other_charges",
    "round_off",
    "grand_total",
    "amount_in_words",
    "bank_account",
)


@dataclass(frozen=True)
class FieldEvidence:
    path: str
    value: str | None
    boxes: list[dict]
    flags: tuple[str, ...] = ()


def _check_ref(path: str, ref: FieldRef, line_map: dict[str, OcrLine]) -> FieldEvidence:
    if ref.value is None:
        return FieldEvidence(path=path, value=None, boxes=[], flags=())

    matched_lines = [line_map[lid] for lid in ref.evidence if lid in line_map]
    if not ref.evidence or len(matched_lines) != len(ref.evidence):
        return FieldEvidence(path=path, value=ref.value, boxes=[], flags=("EVIDENCE_MISMATCH",))

    cited_texts = [ln.text for ln in matched_lines]
    if not in_evidence(ref.value, cited_texts):
        return FieldEvidence(path=path, value=ref.value, boxes=[], flags=("EVIDENCE_MISMATCH",))

    boxes = [
        {"page": ln.page, "line_id": ln.line_id, "bbox": list(ln.bbox)} for ln in matched_lines
    ]
    return FieldEvidence(path=path, value=ref.value, boxes=boxes, flags=())


def check_extraction_evidence(inv: InvoiceRaw, ocr: OcrDoc) -> dict[str, FieldEvidence]:
    """Verify every non-null extracted FieldRef appears whole in its cited OCR lines."""
    from app.extraction.normalize import derive_line_amounts, derive_tax_rate_from_label

    inv = derive_line_amounts(derive_tax_rate_from_label(inv))
    line_map = {ln.line_id: ln for ln in ocr.lines}
    results: dict[str, FieldEvidence] = {}

    for name in SCALAR_FIELDS:
        ref: FieldRef = getattr(inv, name)
        results[name] = _check_ref(name, ref, line_map)

    for idx, item in enumerate(inv.line_items):
        for sub in (
            "description",
            "item_code",
            "quantity",
            "rate",
            "discount",
            "taxable_value",
            "tax_rate",
            "amount",
        ):
            path = f"line_items[{idx}].{sub}"
            results[path] = _check_ref(path, getattr(item, sub), line_map)

    for idx, tax in enumerate(inv.tax_lines):
        for sub in ("label", "rate", "amount"):
            path = f"tax_lines[{idx}].{sub}"
            results[path] = _check_ref(path, getattr(tax, sub), line_map)

    return results
