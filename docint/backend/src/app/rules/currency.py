"""Currency validation rules C01-C05 (pure functions)."""
import re
from decimal import Decimal

from app.extraction.normalize import Invoice
from app.money.currency import currency_exponent
from app.rules.registry import Issue, Rule, RuleContext, RuleRegistry

CURRENCY_CODE_RE = re.compile(r"\b(BDT|INR|USD|EUR|GBP|JPY|KWD|AUD|CAD|SGD)\b")


def rule_c01(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    curr_flags = ctx.norm_flags.get("currency", [])
    if inv.currency is None or "AMBIGUOUS_CURRENCY" in curr_flags or "MISSING_CURRENCY" in curr_flags:
        return [
            Issue(
                "C01",
                "hard",
                ("currency",),
                "Currency is missing or ambiguous (e.g. bare $ or Rs)",
                actual=inv.currency,
            )
        ]
    return []


def _is_money_path(path: str) -> bool:
    if path in ("subtotal", "discount_total", "other_charges", "round_off", "grand_total"):
        return True
    if path.startswith("line_items[") and path.endswith((".rate", ".discount", ".taxable_value", ".amount")):
        return True
    if path.startswith("tax_lines[") and path.endswith(".amount"):
        return True
    return False


def rule_c02(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    exp = currency_exponent(inv.currency)
    bad_fields: list[str] = []
    for path, flags in ctx.norm_flags.items():
        if "INVALID_AMOUNT" in flags and _is_money_path(path):
            bad_fields.append(path)

    for name in ("subtotal", "discount_total", "other_charges", "round_off", "grand_total"):
        val: Decimal | None = getattr(inv, name)
        if val is not None:
            tup_exp = val.as_tuple().exponent
            if isinstance(tup_exp, int) and -tup_exp > exp:
                bad_fields.append(name)

    for i, item in enumerate(inv.line_items):
        for sub in ("rate", "discount", "taxable_value", "amount"):
            val = getattr(item, sub)
            if val is not None:
                tup_exp = val.as_tuple().exponent
                if isinstance(tup_exp, int) and -tup_exp > exp:
                    bad_fields.append(f"line_items[{i}].{sub}")

    for i, tax in enumerate(inv.tax_lines):
        if tax.amount is not None:
            tup_exp = tax.amount.as_tuple().exponent
            if isinstance(tup_exp, int) and -tup_exp > exp:
                bad_fields.append(f"tax_lines[{i}].amount")

    if bad_fields:
        return [
            Issue(
                "C02",
                "hard",
                tuple(dict.fromkeys(bad_fields)),
                f"Amount decimal places exceed {exp} for currency {inv.currency or 'unknown'}",
            )
        ]
    return []


def rule_c03(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    if not ctx.ocr_text or inv.secondary_currency is not None:
        return []
    found = set(CURRENCY_CODE_RE.findall(ctx.ocr_text.upper()))
    if len(found) > 1:
        return [
            Issue(
                "C03",
                "hard",
                ("currency", "secondary_currency"),
                "Multiple currencies appear in document without declared secondary_currency",
                actual=", ".join(sorted(found)),
            )
        ]
    return []


def rule_c04(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    if inv.secondary_currency is None or inv.exchange_rate is None or ctx.secondary_equivalent is None:
        return []
    if inv.grand_total is None:
        return []
    tol = Decimal(10) ** (-currency_exponent(inv.secondary_currency))
    expected = inv.grand_total * inv.exchange_rate
    if abs(expected - ctx.secondary_equivalent) > tol:
        return [
            Issue(
                "C04",
                "hard",
                ("exchange_rate", "grand_total"),
                "grand_total * exchange_rate does not equal printed secondary equivalent",
                expected=str(expected),
                actual=str(ctx.secondary_equivalent),
            )
        ]
    return []


def rule_c05(inv: Invoice, ctx: RuleContext) -> list[Issue]:
    if ctx.base_amount is not None and (not ctx.fx_source or ctx.fx_date is None):
        return [
            Issue(
                "C05",
                "soft",
                ("currency",),
                "Computed FX conversion is missing fx_source or fx_date",
            )
        ]
    return []


CURRENCY_RULES: tuple[Rule, ...] = (
    Rule("C01", "hard", rule_c01),
    Rule("C02", "hard", rule_c02),
    Rule("C03", "hard", rule_c03),
    Rule("C04", "hard", rule_c04),
    Rule("C05", "soft", rule_c05),
)


def register_currency_rules(registry: RuleRegistry) -> RuleRegistry:
    for rule in CURRENCY_RULES:
        registry.register(rule)
    return registry
