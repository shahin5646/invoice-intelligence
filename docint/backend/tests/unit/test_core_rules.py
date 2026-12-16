from datetime import date
from decimal import Decimal

import pytest

from app.extraction.normalize import Invoice, InvoiceLineItem, InvoiceTaxLine
from app.rules.core import business_key_for, register_core_rules
from app.rules.registry import RuleContext, RuleRegistry


def _reg() -> RuleRegistry:
    return register_core_rules(RuleRegistry())


def _base_invoice(**overrides) -> Invoice:
    defaults = dict(
        supplier_name="Dhaka Traders",
        supplier_tax_id="0000000000101",
        invoice_number="M63/2026/001",
        invoice_date=date(2026, 10, 11),
        due_date=date(2026, 10, 25),
        currency="BDT",
        line_items=[
            InvoiceLineItem(
                description="Goods",
                quantity=Decimal("10"),
                rate=Decimal("100.00"),
                discount=Decimal("0.00"),
                taxable_value=Decimal("1000.00"),
                tax_rate=Decimal("15"),
                amount=Decimal("1150.00"),
            )
        ],
        tax_lines=[InvoiceTaxLine(label="VAT", rate=Decimal("15"), amount=Decimal("150.00"))],
        grand_total=Decimal("1150.00"),
        amount_in_words="One thousand one hundred fifty taka only",
    )
    defaults.update(overrides)
    return Invoice(**defaults)


@pytest.mark.parametrize(
    "rule_id, inv_patch, ctx_patch, expect_fail",
    [
        ("V06", {}, {}, False),
        (
            "V06",
            {
                "line_items": [
                    InvoiceLineItem(
                        quantity=Decimal("2"),
                        rate=Decimal("100.00"),
                        discount=Decimal("10.00"),
                        taxable_value=Decimal("180.00"),
                    )
                ]
            },
            {},
            True,
        ),
        ("V07", {}, {}, False),
        (
            "V07",
            {
                "line_items": [
                    InvoiceLineItem(
                        taxable_value=Decimal("1000.00"),
                        tax_rate=Decimal("15"),
                        amount=Decimal("1200.00"),
                    )
                ]
            },
            {},
            True,
        ),
        ("V09", {}, {}, False),
        ("V09", {"grand_total": Decimal("1780.00")}, {}, True),
        ("V10", {}, {}, False),
        ("V10", {"amount_in_words": "Two thousand taka only"}, {}, True),
        ("V11", {}, {"as_of": date(2026, 10, 30)}, False),
        ("V11", {"invoice_date": date(2026, 12, 1)}, {"as_of": date(2026, 10, 30)}, True),
        ("V11", {"due_date": date(2026, 10, 1)}, {"as_of": date(2026, 10, 30)}, True),
        ("V14", {}, {"jurisdiction": "BD-VAT"}, False),
        (
            "V14",
            {},
            {
                "jurisdiction": "BD-VAT",
                "existing_business_keys": frozenset({business_key_for(_base_invoice(), "BD-VAT")}),
            },
            True,
        ),
        ("V15", {}, {}, False),
        (
            "V15",
            {},
            {"near_duplicate_keys": frozenset({("0000000000101", Decimal("1150.00"))})},
            True,
        ),
        ("V20", {}, {"evidence_flags": {"grand_total": ()}}, False),
        ("V20", {}, {"evidence_flags": {"grand_total": ("EVIDENCE_MISMATCH",)}}, True),
        ("V21", {}, {"jurisdiction": "BD-VAT"}, False),
        ("V21", {"invoice_number": None}, {"jurisdiction": "BD-VAT"}, True),
        ("V21", {"supplier_tax_id": None}, {"jurisdiction": "BD-VAT"}, True),
        ("V21", {"supplier_tax_id": None}, {"jurisdiction": "GENERIC"}, False),
    ],
)
def test_core_rules_table(rule_id, inv_patch, ctx_patch, expect_fail):
    reg = _reg()
    inv = _base_invoice(**inv_patch)
    ctx = RuleContext(**{"as_of": date(2026, 10, 30), **ctx_patch})
    issues = reg.run(inv, ctx, [rule_id])
    assert (len(issues) > 0) is expect_fail
    if expect_fail:
        assert all(i.rule_id == rule_id for i in issues)


def test_v22_soft_flag_ambiguous_dates_and_retains_value():
    from app.extraction.normalize import normalize_invoice
    from app.extraction.schema_llm import FieldRef, InvoiceRaw
    from app.rules.core import missing_required_invoice_fields

    reg = _reg()
    kwargs = {f: FieldRef() for f in InvoiceRaw.model_fields if f not in ("line_items", "tax_lines")}
    kwargs["supplier_name"] = FieldRef(value="Acme Corp", evidence=["p1.1"])
    kwargs["invoice_number"] = FieldRef(value="INV-100", evidence=["p1.2"])
    kwargs["currency"] = FieldRef(value="USD", evidence=["p1.3"])
    kwargs["subtotal"] = FieldRef(value="100.00", evidence=["p1.4"])
    kwargs["grand_total"] = FieldRef(value="100.00", evidence=["p1.5"])

    for raw_date, dmy_want, mdy_want in (
        ("03/10/2026", date(2026, 10, 3), date(2026, 3, 10)),
        ("12/11/2026", date(2026, 11, 12), date(2026, 12, 11)),
    ):
        raw = InvoiceRaw(
            **{
                **kwargs,
                "line_items": [],
                "tax_lines": [],
                "invoice_date": FieldRef(value=raw_date, evidence=["p1.6"]),
            }
        )
        norm = normalize_invoice(raw, jurisdiction="GENERIC")
        assert norm.invoice.invoice_date == dmy_want
        ctx = RuleContext(jurisdiction="GENERIC", norm_flags=norm.flags)
        issues = reg.run(norm.invoice, ctx, ["V21", "V22"])
        assert [i.rule_id for i in issues] == ["V22"]
        assert issues[0].severity == "soft"
        assert dmy_want.isoformat() in issues[0].message
        assert mdy_want.isoformat() in issues[0].message
        assert missing_required_invoice_fields(norm.invoice, jurisdiction="GENERIC") == []

        bd_norm = normalize_invoice(raw, jurisdiction="BD-VAT")
        assert bd_norm.invoice.invoice_date == dmy_want
        assert not reg.run(
            bd_norm.invoice,
            RuleContext(jurisdiction="BD-VAT", norm_flags=bd_norm.flags),
            ["V22"],
        )
