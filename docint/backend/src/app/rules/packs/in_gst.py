"""India GST (IN-GST) jurisdiction pack and rules V01-V05, V08, V12, V13, V17 (M11.4)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from app.extraction.normalize import Invoice
from app.money.parsing import clean
from app.reading.types import OcrDoc
from app.rules.gstin import _GSTIN, check_digit
from app.rules.registry import Issue, Rule, RuleContext

VALID_STATE_CODES = frozenset({f"{i:02d}" for i in range(1, 39)} | {"97", "99"})
DEFAULT_GST_SLABS = frozenset(
    {Decimal("0"), Decimal("3"), Decimal("5"), Decimal("12"), Decimal("18"), Decimal("28")}
)
GST_INV_NO_RE = re.compile(r"^[A-Za-z0-9/-]{1,16}$")
HSN_RE = re.compile(r"^\d{4}(\d{2})?(\d{2})?$")
SAC_RE = re.compile(r"^99\d{4}$")
POS_CODE_RE = re.compile(r"\b(\d{2})\b")
GST_MARKERS = ("gstin", "cgst", "sgst", "igst", "utgst", "hsn", "sac", "inr", "place of supply")


def _norm_gstin(s: str) -> str:
    return re.sub(r"\s+", "", clean(s)).upper()


def _pos_state_code(inv: Invoice) -> str | None:
    if not inv.place_of_supply:
        return None
    m = POS_CODE_RE.search(inv.place_of_supply)
    if m and m.group(1) in VALID_STATE_CODES:
        return m.group(1)
    return None


def rule_v01(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """V01: GSTIN matches the 15-character format (supplier and buyer)."""
    issues: list[Issue] = []
    for field_name, val in (
        ("supplier_tax_id", inv.supplier_tax_id),
        ("buyer_tax_id", inv.buyer_tax_id),
    ):
        if val is not None and not _GSTIN.fullmatch(_norm_gstin(val)):
            issues.append(
                Issue(
                    "V01",
                    "hard",
                    (field_name,),
                    f"{field_name} does not match 15-char GSTIN format",
                    expected="15-char GSTIN",
                    actual=val,
                )
            )
    return issues


def rule_v02(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """V02: GSTIN check digit is correct."""
    issues: list[Issue] = []
    for field_name, val in (
        ("supplier_tax_id", inv.supplier_tax_id),
        ("buyer_tax_id", inv.buyer_tax_id),
    ):
        if val is None:
            continue
        norm = _norm_gstin(val)
        if _GSTIN.fullmatch(norm) and check_digit(norm[:14]) != norm[14]:
            issues.append(
                Issue(
                    "V02",
                    "hard",
                    (field_name,),
                    f"{field_name} GSTIN check digit mismatch",
                    expected=check_digit(norm[:14]),
                    actual=norm[14],
                )
            )
    return issues


def rule_v03(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """V03: GSTIN state code is valid (01-38, 97, 99)."""
    issues: list[Issue] = []
    for field_name, val in (
        ("supplier_tax_id", inv.supplier_tax_id),
        ("buyer_tax_id", inv.buyer_tax_id),
    ):
        if val is None:
            continue
        norm = _norm_gstin(val)
        if len(norm) >= 2 and norm[:2] not in VALID_STATE_CODES:
            issues.append(
                Issue(
                    "V03",
                    "hard",
                    (field_name,),
                    f"Invalid GSTIN state code {norm[:2]}",
                    actual=norm[:2],
                )
            )
    return issues


def rule_v04(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """V04: PAN embedded in supplier GSTIN (chars 3-12) matches printed supplier_pan."""
    if not inv.supplier_tax_id or not inv.supplier_pan:
        return []
    gstin = _norm_gstin(inv.supplier_tax_id)
    pan = _norm_gstin(inv.supplier_pan)
    if len(gstin) == 15 and gstin[2:12] != pan:
        return [
            Issue(
                "V04",
                "soft",
                ("supplier_pan", "supplier_tax_id"),
                "Printed PAN disagrees with PAN embedded in supplier GSTIN",
                expected=gstin[2:12],
                actual=pan,
            )
        ]
    return []


def rule_v05(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """V05: Intra-state uses equal CGST+SGST/UTGST; inter-state/SEZ uses IGST."""
    if not inv.supplier_tax_id or not inv.tax_lines:
        return []
    sup_state = _norm_gstin(inv.supplier_tax_id)[:2]
    pos_state = _pos_state_code(inv)
    if pos_state is None and inv.buyer_tax_id:
        pos_state = _norm_gstin(inv.buyer_tax_id)[:2]
    if pos_state is None:
        return []

    is_sez = bool(inv.place_of_supply and "sez" in inv.place_of_supply.lower())
    inter_state = is_sez or (sup_state != pos_state)

    cgst = sum(
        (t.amount or Decimal("0") for t in inv.tax_lines if (t.label or "").upper() == "CGST"),
        Decimal("0"),
    )
    sgst = sum(
        (
            t.amount or Decimal("0")
            for t in inv.tax_lines
            if (t.label or "").upper() in {"SGST", "UTGST"}
        ),
        Decimal("0"),
    )
    igst = sum(
        (t.amount or Decimal("0") for t in inv.tax_lines if (t.label or "").upper() == "IGST"),
        Decimal("0"),
    )

    if inter_state:
        if igst <= 0 or cgst > 0 or sgst > 0:
            return [
                Issue(
                    "V05",
                    "hard",
                    ("tax_lines",),
                    "Inter-state/SEZ supply must charge IGST without CGST/SGST",
                )
            ]
    else:
        if igst > 0 or cgst <= 0 or sgst <= 0 or abs(cgst - sgst) > Decimal("0.01"):
            return [
                Issue(
                    "V05",
                    "hard",
                    ("tax_lines",),
                    "Intra-state supply must charge equal CGST and SGST/UTGST without IGST",
                )
            ]
    return []


def rule_v08(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """V08: Tax rate is in the configured slab set (configurable via ctx.vat_rates)."""
    slabs = ctx.vat_rates or DEFAULT_GST_SLABS
    issues: list[Issue] = []
    for idx, t in enumerate(inv.tax_lines):
        if t.rate is not None and t.rate not in slabs:
            issues.append(
                Issue(
                    "V08",
                    "soft",
                    (f"tax_lines[{idx}].rate",),
                    f"GST rate {t.rate}% not in configured slab table",
                    actual=str(t.rate),
                )
            )
    return issues


def rule_v12(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """V12: GST invoice number up to 16 chars (letters, digits, '-', '/')."""
    if inv.invoice_number and not GST_INV_NO_RE.fullmatch(inv.invoice_number.strip()):
        return [
            Issue(
                "V12",
                "soft",
                ("invoice_number",),
                "GST invoice number exceeds 16 chars or uses disallowed characters",
                actual=inv.invoice_number,
            )
        ]
    return []


def rule_v13(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """V13: HSN is 4, 6, or 8 digits; SAC is 6 digits starting with 99."""
    issues: list[Issue] = []
    for idx, item in enumerate(inv.line_items):
        code = (item.item_code or "").strip()
        if not code:
            continue
        if not (HSN_RE.fullmatch(code) or SAC_RE.fullmatch(code)):
            issues.append(
                Issue(
                    "V13",
                    "soft",
                    (f"line_items[{idx}].item_code",),
                    f"Invalid HSN/SAC code: {code}",
                    actual=code,
                )
            )
    return issues


def rule_v17(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """V17: E-invoice QR payload agrees with extracted values (when QR is present)."""
    if not ctx.qr_payload:
        return []
    mismatches: list[str] = []
    qr = ctx.qr_payload
    if qr.get("supplier_gstin") and inv.supplier_tax_id:
        if _norm_gstin(str(qr["supplier_gstin"])) != _norm_gstin(inv.supplier_tax_id):
            mismatches.append("supplier_tax_id")
    if qr.get("invoice_number") and inv.invoice_number:
        if str(qr["invoice_number"]).strip() != inv.invoice_number.strip():
            mismatches.append("invoice_number")
    if qr.get("invoice_date") and inv.invoice_date:
        if str(qr["invoice_date"]).strip() != inv.invoice_date.isoformat():
            mismatches.append("invoice_date")
    if qr.get("grand_total") is not None and inv.grand_total is not None:
        if Decimal(str(qr["grand_total"])) != inv.grand_total:
            mismatches.append("grand_total")
    if mismatches:
        return [
            Issue(
                "V17",
                "hard",
                tuple(mismatches),
                f"E-invoice QR payload disagrees with extracted fields: {', '.join(mismatches)}",
            )
        ]
    return []


class INGstPack:
    """India GST jurisdiction pack."""

    code = "IN-GST"
    default_currency = "INR"

    def detect(self, ocr: OcrDoc) -> float:
        text = " ".join(ln.text for ln in ocr.lines).lower()
        hits = sum(1 for m in GST_MARKERS if m in text)
        return min(1.0, hits / 3.0)

    def normalise_tax_id(self, s: str) -> str:
        return _norm_gstin(s)

    def fiscal_year(self, d: date) -> str:
        start = d.year if d.month >= 4 else d.year - 1
        return f"{start}-{str(start + 1)[-2:]}"

    def tax_rate_set(self, as_of: date) -> set[Decimal]:
        return set(DEFAULT_GST_SLABS)

    def expected_tax_lines(self, inv: Invoice) -> list[str]:
        sup = _norm_gstin(inv.supplier_tax_id)[:2] if inv.supplier_tax_id else None
        pos = _pos_state_code(inv)
        if sup and pos and sup == pos:
            return ["CGST", "SGST"]
        return ["IGST"]

    def rules(self) -> list[Rule]:
        return [
            Rule("V01", "hard", rule_v01),
            Rule("V02", "hard", rule_v02),
            Rule("V03", "hard", rule_v03),
            Rule("V04", "soft", rule_v04),
            Rule("V05", "hard", rule_v05),
            Rule("V08", "soft", rule_v08),
            Rule("V12", "soft", rule_v12),
            Rule("V13", "soft", rule_v13),
            Rule("V17", "hard", rule_v17),
        ]
