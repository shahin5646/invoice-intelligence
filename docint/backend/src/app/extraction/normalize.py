"""Strict domain Invoice model and deterministic normalisation from InvoiceRaw."""
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field

from app.extraction.schema_llm import FieldRef, InvoiceRaw
from app.money.currency import resolve_currency
from app.money.dates import parse_date
from app.money.parsing import parse_amount


class InvoiceLineItem(BaseModel):
    description: str | None = None
    item_code: str | None = None
    quantity: Decimal | None = None
    rate: Decimal | None = None
    discount: Decimal | None = None
    taxable_value: Decimal | None = None
    tax_rate: Decimal | None = None
    amount: Decimal | None = None


class InvoiceTaxLine(BaseModel):
    label: str | None = None
    rate: Decimal | None = None
    amount: Decimal | None = None


class Invoice(BaseModel):
    document_kind: str | None = None
    supplier_name: str | None = None
    supplier_tax_id: str | None = None
    supplier_pan: str | None = None
    buyer_name: str | None = None
    buyer_tax_id: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    place_of_supply: str | None = None
    reverse_charge: str | None = None
    currency: str | None = None
    secondary_currency: str | None = None
    exchange_rate: Decimal | None = None
    line_items: list[InvoiceLineItem] = Field(default_factory=list)
    subtotal: Decimal | None = None
    discount_total: Decimal | None = None
    other_charges: Decimal | None = None
    tax_lines: list[InvoiceTaxLine] = Field(default_factory=list)
    round_off: Decimal | None = None
    grand_total: Decimal | None = None
    amount_in_words: str | None = None
    bank_account: str | None = None


class NormalizedResult(BaseModel):
    invoice: Invoice
    flags: dict[str, list[str]] = Field(default_factory=dict)


def _norm_amount(
    raw: str | None, path: str, exponent: int, flags: dict[str, list[str]]
) -> Decimal | None:
    if raw is None:
        return None
    dec = parse_amount(raw, exponent=exponent)
    if dec is None:
        flags[path].append("INVALID_AMOUNT")
    return dec


_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_TAX_LABEL_PCT_RE = re.compile(
    r"^\s*([^\d০-৯()%@]+?)\s*(?:@)?\s*\(?\s*([0-9০-৯]+(?:\.[0-9০-৯]+)?)\s*%\s*\)?\s*$"
)
_PCT_VALUE_RE = re.compile(r"^\s*([0-9০-৯]+(?:\.[0-9০-৯]+)?)\s*%?\s*$")


def derive_tax_rate_from_label(raw: InvoiceRaw) -> InvoiceRaw:
    """Normalise tax labels (strip trailing %) and rates (accept %, spaces, Bengali digits)."""
    new_taxes = []
    changed = False
    for tax in raw.tax_lines:
        label_val = tax.label.value
        label_ev = list(tax.label.evidence)
        clean_label = label_val
        pct_from_label: str | None = None
        if label_val:
            if m := _TAX_LABEL_PCT_RE.match(label_val):
                clean_label = m.group(1).strip()
                pct_from_label = m.group(2).translate(_BN_DIGITS)

        rate_val = tax.rate.value
        clean_rate = rate_val
        if rate_val and rate_val.strip():
            if rm := _PCT_VALUE_RE.match(rate_val):
                clean_rate = rm.group(1).translate(_BN_DIGITS)
        elif pct_from_label is not None:
            clean_rate = pct_from_label

        rate_ev = list(tax.rate.evidence) if tax.rate.evidence else label_ev
        ev_changed = clean_rate is not None and rate_ev != tax.rate.evidence
        if clean_label != label_val or clean_rate != rate_val or ev_changed:
            new_rate_ev = rate_ev if clean_rate is not None else []
            new_taxes.append(
                tax.model_copy(
                    update={
                        "label": FieldRef(value=clean_label, evidence=label_ev),
                        "rate": FieldRef(value=clean_rate, evidence=new_rate_ev),
                    }
                )
            )
            changed = True
            continue
        new_taxes.append(tax)
    return raw.model_copy(update={"tax_lines": new_taxes}) if changed else raw


def derive_line_amounts(raw: InvoiceRaw) -> InvoiceRaw:
    """Copy taxable_value (value and evidence) into amount when line amount is missing."""
    new_items = []
    changed = False
    for item in raw.line_items:
        has_amount = bool(item.amount.value and item.amount.value.strip())
        has_taxable = bool(item.taxable_value.value and item.taxable_value.value.strip())
        if not has_amount and has_taxable:
            new_items.append(
                item.model_copy(
                    update={
                        "amount": FieldRef(
                            value=item.taxable_value.value,
                            evidence=list(item.taxable_value.evidence),
                        )
                    }
                )
            )
            changed = True
            continue
        new_items.append(item)
    return raw.model_copy(update={"line_items": new_items}) if changed else raw


def normalize_invoice(
    raw: InvoiceRaw,
    *,
    jurisdiction: str = "GENERIC",
    tenant_currency: str | None = None,
) -> NormalizedResult:
    """Deterministically normalise string-typed InvoiceRaw into strict Invoice with Decimal & date.

    If a line item has `amount` None and `taxable_value` present, `amount` is populated from
    `taxable_value` (preserving its evidence). If `subtotal` is omitted, it is derived as the
    sum of line-item amounts and flagged with `DERIVED_SUBTOTAL` in `flags["subtotal"]`.
    """
    raw = derive_line_amounts(derive_tax_rate_from_label(raw))
    flags: dict[str, list[str]] = defaultdict(list)

    curr = resolve_currency(
        raw.currency.value, jurisdiction=jurisdiction, tenant_default=tenant_currency
    )
    if curr.flag:
        flags["currency"].append(curr.flag)

    sec_code: str | None = None
    if raw.secondary_currency.value is not None:
        sec = resolve_currency(raw.secondary_currency.value, jurisdiction="GENERIC")
        sec_code = sec.code
        if sec.flag:
            flags["secondary_currency"].append(sec.flag)

    inv_date, inv_date_flag = parse_date(raw.invoice_date.value, jurisdiction=jurisdiction)
    if inv_date_flag:
        flags["invoice_date"].append(inv_date_flag)

    due_date, due_date_flag = parse_date(raw.due_date.value, jurisdiction=jurisdiction)
    if due_date_flag:
        flags["due_date"].append(due_date_flag)

    exp = curr.exponent
    line_items = [
        InvoiceLineItem(
            description=item.description.value,
            item_code=item.item_code.value,
            quantity=_norm_amount(item.quantity.value, f"line_items[{i}].quantity", 4, flags),
            rate=_norm_amount(item.rate.value, f"line_items[{i}].rate", exp, flags),
            discount=_norm_amount(item.discount.value, f"line_items[{i}].discount", exp, flags),
            taxable_value=_norm_amount(
                item.taxable_value.value, f"line_items[{i}].taxable_value", exp, flags
            ),
            tax_rate=_norm_amount(item.tax_rate.value, f"line_items[{i}].tax_rate", 4, flags),
            amount=_norm_amount(item.amount.value, f"line_items[{i}].amount", exp, flags),
        )
        for i, item in enumerate(raw.line_items)
    ]

    tax_lines = [
        InvoiceTaxLine(
            label=tax.label.value,
            rate=_norm_amount(tax.rate.value, f"tax_lines[{i}].rate", 4, flags),
            amount=_norm_amount(tax.amount.value, f"tax_lines[{i}].amount", exp, flags),
        )
        for i, tax in enumerate(raw.tax_lines)
    ]

    subtotal_val = _norm_amount(raw.subtotal.value, "subtotal", exp, flags)
    if subtotal_val is None and line_items:
        line_amounts = [it.amount for it in line_items if it.amount is not None]
        if line_amounts:
            subtotal_val = sum(line_amounts, Decimal("0"))
            flags["subtotal"].append("DERIVED_SUBTOTAL")

    invoice = Invoice(
        document_kind=raw.document_kind.value,
        supplier_name=raw.supplier_name.value,
        supplier_tax_id=raw.supplier_tax_id.value,
        supplier_pan=raw.supplier_pan.value,
        buyer_name=raw.buyer_name.value,
        buyer_tax_id=raw.buyer_tax_id.value,
        invoice_number=raw.invoice_number.value,
        invoice_date=inv_date,
        due_date=due_date,
        place_of_supply=raw.place_of_supply.value,
        reverse_charge=raw.reverse_charge.value,
        currency=curr.code,
        secondary_currency=sec_code,
        exchange_rate=_norm_amount(raw.exchange_rate.value, "exchange_rate", 6, flags),
        line_items=line_items,
        subtotal=subtotal_val,
        discount_total=_norm_amount(raw.discount_total.value, "discount_total", exp, flags),
        other_charges=_norm_amount(raw.other_charges.value, "other_charges", exp, flags),
        tax_lines=tax_lines,
        round_off=_norm_amount(raw.round_off.value, "round_off", exp, flags),
        grand_total=_norm_amount(raw.grand_total.value, "grand_total", exp, flags),
        amount_in_words=raw.amount_in_words.value,
        bank_account=raw.bank_account.value,
    )
    return NormalizedResult(invoice=invoice, flags=dict(flags))
