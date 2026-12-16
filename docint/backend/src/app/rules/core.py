"""Core pure-function validation rules (V06, V07, V09, V10, V11, V14, V15, V20, V21)."""
import re
from datetime import date
from decimal import Decimal

from app.extraction.normalize import Invoice
from app.money.currency import currency_exponent
from app.money.parsing import clean
from app.rules.packs.bd_vat import BDVatPack
from app.rules.packs.generic import GenericPack
from app.rules.registry import Issue, Rule, RuleContext, RuleRegistry

ZERO = Decimal("0")

_WORDS_ONES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19,
}
_WORDS_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_WORDS_SCALE = {
    "hundred": 100,
    "thousand": 1000,
    "lakh": 100_000,
    "lac": 100_000,
    "million": 1_000_000,
    "crore": 10_000_000,
}


def _minor_unit(inv: Invoice) -> Decimal:
    return Decimal(10) ** (-currency_exponent(inv.currency))


def _words_to_int(text: str) -> int | None:
    """Parse integer part of English/South-Asian number words; return None if unparseable."""
    cleaned = re.sub(r"[^a-z\s]", " ", text.lower())
    cleaned = re.sub(r"\b(taka|rupees|dollars|only|and|bdt|inr|usd)\b", " ", cleaned)
    tokens = cleaned.split()
    if not tokens:
        return None
    total = 0
    current = 0
    saw_word = False
    for tok in tokens:
        if tok in _WORDS_ONES:
            current += _WORDS_ONES[tok]
            saw_word = True
        elif tok in _WORDS_TENS:
            current += _WORDS_TENS[tok]
            saw_word = True
        elif tok == "hundred":
            current = (current or 1) * 100
            saw_word = True
        elif tok in _WORDS_SCALE:
            total += (current or 1) * _WORDS_SCALE[tok]
            current = 0
            saw_word = True
        else:
            return None
    return (total + current) if saw_word else None


def rule_v06(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    tol = ctx.line_tolerance if ctx.line_tolerance is not None else _minor_unit(inv)
    issues: list[Issue] = []
    for i, item in enumerate(inv.line_items):
        if item.quantity is None or item.rate is None or item.taxable_value is None:
            continue
        discount = item.discount or ZERO
        expected = item.quantity * item.rate - discount
        if abs(expected - item.taxable_value) > tol:
            issues.append(
                Issue(
                    "V06",
                    "hard",
                    (f"line_items[{i}].taxable_value",),
                    "Line quantity * rate - discount does not equal taxable value",
                    expected=str(expected),
                    actual=str(item.taxable_value),
                )
            )
    return issues


def rule_v07(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    tol = ctx.line_tolerance if ctx.line_tolerance is not None else _minor_unit(inv)
    issues: list[Issue] = []
    for i, item in enumerate(inv.line_items):
        if item.taxable_value is None or item.tax_rate is None or item.amount is None:
            continue
        if item.amount <= item.taxable_value:
            continue
        expected_tax = item.taxable_value * item.tax_rate / Decimal("100")
        actual_tax = item.amount - item.taxable_value
        if abs(expected_tax - actual_tax) > tol:
            issues.append(
                Issue(
                    "V07",
                    "hard",
                    (f"line_items[{i}].amount",),
                    "Line taxable value * tax rate does not equal line tax",
                    expected=str(expected_tax),
                    actual=str(actual_tax),
                )
            )
    return issues


def rule_v09(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    if inv.grand_total is None or not inv.line_items:
        return []
    line_sum = ZERO
    for item in inv.line_items:
        val = item.taxable_value if item.taxable_value is not None else item.amount
        if val is None:
            return []
        line_sum += val
    tax_sum = sum((t.amount for t in inv.tax_lines if t.amount is not None), ZERO)
    expected = (
        line_sum
        - (inv.discount_total or ZERO)
        + (inv.other_charges or ZERO)
        + tax_sum
        + (inv.round_off or ZERO)
    )
    tol = ctx.round_off_limit if inv.round_off is None else _minor_unit(inv)
    if abs(expected - inv.grand_total) > tol:
        return [
            Issue(
                "V09",
                "hard",
                ("grand_total",),
                "Invoice lines + taxes + charges - discount do not equal grand total",
                expected=str(expected),
                actual=str(inv.grand_total),
            )
        ]
    return []


def rule_v10(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    if not inv.amount_in_words or inv.grand_total is None:
        return []
    parsed = _words_to_int(inv.amount_in_words)
    if parsed is None:
        return []
    if Decimal(parsed) != int(inv.grand_total):
        return [
            Issue(
                "V10",
                "soft",
                ("amount_in_words", "grand_total"),
                "Amount in words does not match grand total",
                expected=str(int(inv.grand_total)),
                actual=str(parsed),
            )
        ]
    return []


def rule_v11(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    issues: list[Issue] = []
    ref_today = ctx.as_of or date.today()
    if inv.invoice_date is not None and inv.invoice_date > ref_today:
        issues.append(
            Issue(
                "V11",
                "soft",
                ("invoice_date",),
                "Invoice date is in the future",
                expected=f"<= {ref_today.isoformat()}",
                actual=inv.invoice_date.isoformat(),
            )
        )
    if inv.invoice_date is not None and inv.due_date is not None and inv.due_date < inv.invoice_date:
        issues.append(
            Issue(
                "V11",
                "soft",
                ("due_date",),
                "Due date is earlier than invoice date",
                expected=f">= {inv.invoice_date.isoformat()}",
                actual=inv.due_date.isoformat(),
            )
        )
    return issues


def business_key_for(inv: Invoice, jurisdiction: str) -> tuple | None:
    if not inv.invoice_number or not inv.invoice_date:
        return None
    pack = BDVatPack() if jurisdiction == "BD-VAT" else GenericPack()
    supplier_raw = inv.supplier_tax_id or inv.supplier_name
    if not supplier_raw:
        return None
    supplier_key = pack.normalise_tax_id(supplier_raw)
    return (jurisdiction, supplier_key, clean(inv.invoice_number), pack.fiscal_year(inv.invoice_date))


def rule_v14(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    key = business_key_for(inv, ctx.jurisdiction)
    if key is not None and key in ctx.existing_business_keys:
        return [
            Issue(
                "V14",
                "hard",
                ("invoice_number",),
                "Duplicate invoice business key already exists",
                actual=str(key),
            )
        ]
    return []


def rule_v15(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    supplier_raw = inv.supplier_tax_id or inv.supplier_name
    if not supplier_raw or inv.grand_total is None:
        return []
    pair = (clean(supplier_raw).casefold(), inv.grand_total)
    if pair in ctx.near_duplicate_keys:
        return [
            Issue(
                "V15",
                "soft",
                ("invoice_number", "grand_total"),
                "Possible near-duplicate: same supplier and amount",
            )
        ]
    return []


def _norm_vendor(name: str) -> str:
    return " ".join(name.strip().lower().split())


def rule_v16(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """V16: GSTIN/BIN and vendor name agree with the vendor master (industry, soft)."""
    issues: list[Issue] = []
    if ctx.vendor_master_tax_id and inv.supplier_tax_id:
        pack = BDVatPack() if ctx.jurisdiction == "BD-VAT" else GenericPack()
        got_tax = pack.normalise_tax_id(inv.supplier_tax_id)
        want_tax = pack.normalise_tax_id(ctx.vendor_master_tax_id)
        if got_tax != want_tax:
            issues.append(
                Issue(
                    "V16",
                    "soft",
                    ("supplier_tax_id",),
                    "Supplier tax ID disagrees with vendor master",
                    expected=want_tax,
                    actual=got_tax,
                )
            )
    if ctx.vendor_master_name and inv.supplier_name:
        got_name = _norm_vendor(inv.supplier_name)
        allowed = {_norm_vendor(ctx.vendor_master_name)} | {
            _norm_vendor(a) for a in ctx.vendor_master_aliases
        }
        if got_name not in allowed:
            issues.append(
                Issue(
                    "V16",
                    "soft",
                    ("supplier_name",),
                    "Supplier name disagrees with vendor master",
                    expected=ctx.vendor_master_name,
                    actual=inv.supplier_name,
                )
            )
    return issues


def rule_v20(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """Emit V20 for fields flagged EVIDENCE_MISMATCH by M2.2 extraction evidence check."""
    issues: list[Issue] = []
    for path, flags in ctx.evidence_flags.items():
        if "EVIDENCE_MISMATCH" in flags:
            issues.append(
                Issue("V20", "hard", (path,), f"Field {path} could not be matched to cited OCR lines")
            )
    return issues


BASE_REQUIRED_INVOICE_FIELDS: tuple[str, ...] = (
    "supplier_name",
    "invoice_number",
    "invoice_date",
    "currency",
    "grand_total",
)


def missing_required_invoice_fields(
    data: Invoice | dict[str, object],
    *,
    jurisdiction: str = "GENERIC",
) -> list[str]:
    """Return missing critical invoice fields using the same rule as V21."""
    required = list(BASE_REQUIRED_INVOICE_FIELDS)
    if (jurisdiction or "GENERIC") != "GENERIC":
        required.append("supplier_tax_id")
    missing: list[str] = []
    for name in required:
        val = getattr(data, name) if isinstance(data, Invoice) else data.get(name)
        if val is None or (isinstance(val, str) and val.strip() == ""):
            missing.append(name)
    return missing


def rule_v21(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    missing = missing_required_invoice_fields(inv, jurisdiction=ctx.jurisdiction)
    if missing:
        return [
            Issue(
                "V21",
                "hard",
                tuple(missing),
                f"Critical field(s) missing: {', '.join(missing)}",
            )
        ]
    return []


def rule_v22(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    """Emit a soft warning when a date field was ambiguous and both readings apply."""
    issues: list[Issue] = []
    for field in ("invoice_date", "due_date"):
        for flag in ctx.norm_flags.get(field, ()):
            if flag.startswith("AMBIGUOUS_DATE"):
                label = field.replace("_", " ")
                detail = flag[len("AMBIGUOUS_DATE") :].strip()
                msg = (
                    f"Ambiguous {label} {detail}; treated as dd/mm"
                    if detail
                    else f"Ambiguous {label}; date could not be parsed"
                )
                issues.append(Issue("V22", "soft", (field,), msg))
                break
    return issues


CORE_RULES: tuple[Rule, ...] = (
    Rule("V06", "hard", rule_v06),
    Rule("V07", "hard", rule_v07),
    Rule("V09", "hard", rule_v09),
    Rule("V10", "soft", rule_v10),
    Rule("V11", "soft", rule_v11),
    Rule("V14", "hard", rule_v14),
    Rule("V15", "soft", rule_v15),
    Rule("V16", "soft", rule_v16),
    Rule("V20", "hard", rule_v20),
    Rule("V21", "hard", rule_v21),
    Rule("V22", "soft", rule_v22),
)


def register_core_rules(registry: RuleRegistry) -> RuleRegistry:
    for rule in CORE_RULES:
        registry.register(rule)
    return registry
