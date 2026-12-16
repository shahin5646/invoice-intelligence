"""Bangladesh VAT (BD-VAT / Mushak 6.3) jurisdiction pack and rules B01-B07."""
import re
from datetime import date
from decimal import Decimal

from app.extraction.normalize import Invoice
from app.money.parsing import clean
from app.reading.types import OcrDoc
from app.rules.registry import Issue, Rule, RuleContext

BIN_RE = re.compile(r"\b\d{9}-\d{4}\b|\b\d{13}\b")
BIN_13_RE = re.compile(r"^\d{13}$")
BD_MARKERS = ("mushak", "bin", "bangladesh", "dhaka", "bdt", "৳", "tk.", "tk ")
DEFAULT_VAT_RATES = {Decimal("0"), Decimal("5"), Decimal("7.5"), Decimal("10"), Decimal("15")}


def _norm_bin(s: str) -> str:
    return re.sub(r"[\s-]+", "", clean(s))


def rule_b01(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """Supplier/buyer BIN is 13 digits (printed NNNNNNNNN-NNNN).

    NBR publishes no check-digit algorithm, so B01 checks 13-digit format only and does not invent one.
    Buyer BIN format is hard; missing buyer BIN above threshold is configurable soft.
    """
    issues: list[Issue] = []
    if inv.supplier_tax_id is not None and not BIN_13_RE.fullmatch(_norm_bin(inv.supplier_tax_id)):
        issues.append(
            Issue(
                "B01",
                "hard",
                ("supplier_tax_id",),
                "Supplier BIN must be 13 digits",
                expected="13 digits",
                actual=inv.supplier_tax_id,
            )
        )

    if inv.buyer_tax_id is not None:
        if not BIN_13_RE.fullmatch(_norm_bin(inv.buyer_tax_id)):
            issues.append(
                Issue(
                    "B01",
                    "hard",
                    ("buyer_tax_id",),
                    "Buyer BIN must be 13 digits",
                    expected="13 digits",
                    actual=inv.buyer_tax_id,
                )
            )
    elif inv.grand_total is not None and inv.grand_total > ctx.buyer_bin_required_above:
        issues.append(
            Issue(
                "B01",
                "soft",
                ("buyer_tax_id",),
                f"Buyer BIN missing above {ctx.buyer_bin_required_above} BDT threshold",
            )
        )
    return issues


def rule_b02(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """Document identifies as Mushak 6.3 when OCR text is provided."""
    if not ctx.ocr_text:
        return []
    text = clean(ctx.ocr_text).casefold()
    if "mushak" not in text and "6.3" not in text:
        return [
            Issue(
                "B02",
                "soft",
                ("document_kind",),
                "Document does not identify as a Mushak 6.3 VAT invoice",
            )
        ]
    return []


def _normalize_tax_name(label: str | None) -> str:
    if not label:
        return ""
    norm = " ".join(label.strip().split()).casefold()
    if norm in {"vat", "ভ্যাট", "value added tax", "value-added tax"}:
        return "VAT"
    if norm in {"sd", "supplementary duty"}:
        return "SD"
    return ""


def rule_b03(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """VAT rate must be in configured rate set and line VAT = taxable_value * rate."""
    allowed = set(ctx.vat_rates) if ctx.vat_rates else DEFAULT_VAT_RATES
    tol = ctx.line_tolerance if ctx.line_tolerance is not None else Decimal("0.01")
    issues: list[Issue] = []

    for i, item in enumerate(inv.line_items):
        if item.tax_rate is not None and item.tax_rate not in allowed:
            issues.append(
                Issue(
                    "B03",
                    "hard",
                    (f"line_items[{i}].tax_rate",),
                    "VAT rate is not in configured BD-VAT rate set",
                    expected=", ".join(str(r) for r in sorted(allowed)),
                    actual=str(item.tax_rate),
                )
            )
        if item.taxable_value is not None and item.tax_rate is not None and item.amount is not None:
            if item.amount > item.taxable_value:
                expected_vat = item.taxable_value * item.tax_rate / Decimal("100")
                actual_vat = item.amount - item.taxable_value
                if abs(expected_vat - actual_vat) > tol:
                    issues.append(
                        Issue(
                            "B03",
                            "hard",
                            (f"line_items[{i}].amount",),
                            "Line VAT does not equal taxable_value * VAT rate",
                            expected=str(expected_vat),
                            actual=str(actual_vat),
                        )
                    )

    has_sd = any(_normalize_tax_name(t.label) == "SD" for t in inv.tax_lines)
    for i, tax in enumerate(inv.tax_lines):
        norm_name = _normalize_tax_name(tax.label)
        if norm_name == "SD":
            continue
        if norm_name != "VAT":
            issues.append(
                Issue(
                    "B03",
                    "not_evaluated",
                    (f"tax_lines[{i}].label",),
                    f"B03 not evaluated: unrecognized tax label {tax.label!r}",
                )
            )
            continue
        if tax.rate is None:
            issues.append(
                Issue(
                    "B03",
                    "not_evaluated",
                    (f"tax_lines[{i}].rate",),
                    "B03 not evaluated: VAT rate is missing",
                )
            )
            continue
        if tax.amount is None:
            issues.append(
                Issue(
                    "B03",
                    "not_evaluated",
                    (f"tax_lines[{i}].amount",),
                    "B03 not evaluated: VAT amount is missing",
                )
            )
            continue
        if tax.rate not in allowed:
            issues.append(
                Issue(
                    "B03",
                    "hard",
                    (f"tax_lines[{i}].rate",),
                    "Summary VAT rate is not in configured BD-VAT rate set",
                    expected=", ".join(str(r) for r in sorted(allowed)),
                    actual=str(tax.rate),
                )
            )
        elif not (ctx.sd_before_vat and has_sd):
            if inv.subtotal is None:
                issues.append(
                    Issue(
                        "B03",
                        "not_evaluated",
                        ("subtotal",),
                        "B03 not evaluated: subtotal is missing",
                    )
                )
            else:
                expected_vat = inv.subtotal * tax.rate / Decimal("100")
                if abs(expected_vat - tax.amount) > tol:
                    issues.append(
                        Issue(
                            "B03",
                            "hard",
                            (f"tax_lines[{i}].amount",),
                            "Summary VAT does not equal subtotal * VAT rate",
                            expected=str(expected_vat),
                            actual=str(tax.amount),
                        )
                    )
    return issues


def rule_b04(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """Supplementary duty (SD), when printed, is applied before VAT when sd_before_vat is True.

    Confirm SD base rules with a VAT practitioner.
    """
    if not ctx.sd_before_vat:
        return []
    sd_lines = [t for t in inv.tax_lines if _normalize_tax_name(t.label) == "SD"]
    vat_lines = [t for t in inv.tax_lines if _normalize_tax_name(t.label) == "VAT"]
    if not sd_lines or not vat_lines:
        return []

    sd_amount = sum((t.amount for t in sd_lines if t.amount is not None), Decimal("0"))
    vat_line = vat_lines[0]
    if inv.subtotal is None or vat_line.rate is None or vat_line.amount is None:
        return [
            Issue(
                "B04",
                "not_evaluated",
                ("tax_lines",),
                "B04 not evaluated: subtotal, VAT rate, or VAT amount is missing",
            )
        ]

    expected_vat = (inv.subtotal + sd_amount) * vat_line.rate / Decimal("100")
    tol = ctx.line_tolerance if ctx.line_tolerance is not None else Decimal("0.50")
    if abs(expected_vat - vat_line.amount) > tol:
        return [
            Issue(
                "B04",
                "soft",
                ("tax_lines",),
                "VAT does not appear to be computed on (taxable value + SD)",
                expected=str(expected_vat),
                actual=str(vat_line.amount),
            )
        ]
    return []


def rule_b05(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """Serial gaps are checked only for invoices issued by the tenant."""
    if not ctx.is_tenant_issued or len(ctx.issued_serial_numbers) < 2:
        return []
    nums = sorted(set(ctx.issued_serial_numbers))
    expected_count = nums[-1] - nums[0] + 1
    if len(nums) != expected_count:
        return [
            Issue(
                "B05",
                "soft",
                ("invoice_number",),
                "Gap detected in tenant-issued invoice serial sequence",
            )
        ]
    return []


def rule_b06(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """Expected currency is BDT; foreign-currency invoices must declare secondary currency."""
    if inv.currency is not None and inv.currency != "BDT" and inv.secondary_currency is None:
        return [
            Issue(
                "B06",
                "soft",
                ("currency", "secondary_currency"),
                "Foreign-currency BD-VAT invoice should declare secondary currency / BDT equivalent",
                expected="BDT",
                actual=inv.currency,
            )
        ]
    return []


def rule_b07(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """NBR fiscal-device QR: signature must verify and payload totals/number must match.

    Payload format unverified (confirm with a VAT practitioner); does not hard-code a QR format.
    """
    if ctx.qr_payload is None:
        return []
    if not ctx.qr_verified:
        return [
            Issue(
                "B07",
                "hard",
                ("grand_total",),
                "Fiscal-device QR signature could not be verified",
            )
        ]
    mismatches: list[str] = []
    if "grand_total" in ctx.qr_payload and inv.grand_total is not None:
        if Decimal(str(ctx.qr_payload["grand_total"])) != inv.grand_total:
            mismatches.append("grand_total")
    if "invoice_number" in ctx.qr_payload and inv.invoice_number is not None:
        if str(ctx.qr_payload["invoice_number"]) != inv.invoice_number:
            mismatches.append("invoice_number")
    if mismatches:
        return [
            Issue(
                "B07",
                "hard",
                tuple(mismatches),
                f"Fiscal-device QR payload mismatch on {', '.join(mismatches)}",
            )
        ]
    return []


BD_VAT_RULES: tuple[Rule, ...] = (
    Rule("B01", "hard", rule_b01),
    Rule("B02", "soft", rule_b02),
    Rule("B03", "hard", rule_b03),
    Rule("B04", "soft", rule_b04),
    Rule("B05", "soft", rule_b05),
    Rule("B06", "soft", rule_b06),
    Rule("B07", "hard", rule_b07),
)


class BDVatPack:
    code = "BD-VAT"
    default_currency = "BDT"

    def detect(self, ocr: OcrDoc) -> float:
        text = clean(" ".join(ln.text for ln in ocr.lines)).casefold()
        if not text:
            return 0.0
        score = 0.0
        if "mushak" in text:
            score += 0.6
        if BIN_RE.search(text):
            score += 0.35
        hits = sum(1 for m in BD_MARKERS if m in text)
        score += min(0.5, hits * 0.2)
        return min(1.0, round(score, 2))

    def normalise_tax_id(self, s: str) -> str:
        return _norm_bin(s)

    def fiscal_year(self, d: date) -> str:
        start_year = d.year if d.month >= 7 else d.year - 1
        return f"{start_year}-{str(start_year + 1)[-2:]}"

    def tax_rate_set(self, as_of: date) -> set[Decimal]:
        return set(DEFAULT_VAT_RATES)

    def expected_tax_lines(self, inv: Invoice) -> list[str]:
        return ["VAT"]

    def rules(self) -> list[Rule]:
        return list(BD_VAT_RULES)
