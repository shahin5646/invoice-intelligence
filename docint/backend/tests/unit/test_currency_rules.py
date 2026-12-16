from datetime import date
from decimal import Decimal

import pytest

from app.extraction.normalize import Invoice
from app.rules.currency import register_currency_rules
from app.rules.registry import RuleContext, RuleRegistry


def _reg() -> RuleRegistry:
    return register_currency_rules(RuleRegistry())


@pytest.mark.parametrize(
    "rule_id, inv_patch, ctx_patch, expect_fail",
    [
        ("C01", {"currency": "BDT"}, {}, False),
        ("C01", {"currency": None}, {"norm_flags": {"currency": ["AMBIGUOUS_CURRENCY"]}}, True),
        ("C02", {"currency": "BDT", "grand_total": Decimal("1150.00")}, {}, False),
        ("C02", {"currency": "JPY", "grand_total": Decimal("1000")}, {}, False),
        ("C02", {"currency": "JPY", "grand_total": Decimal("1000.50")}, {}, True),
        ("C02", {"currency": "BDT", "grand_total": Decimal("100.123")}, {}, True),
        ("C03", {"currency": "BDT"}, {"ocr_text": "Total BDT 1,000.00"}, False),
        ("C03", {"currency": "USD"}, {"ocr_text": "Total USD 100.00 / BDT 12000.00"}, True),
        (
            "C03",
            {"currency": "USD", "secondary_currency": "BDT"},
            {"ocr_text": "Total USD 100.00 / BDT 12000.00"},
            False,
        ),
        (
            "C04",
            {
                "currency": "USD",
                "secondary_currency": "BDT",
                "grand_total": Decimal("100.00"),
                "exchange_rate": Decimal("120.00"),
            },
            {"secondary_equivalent": Decimal("12000.00")},
            False,
        ),
        (
            "C04",
            {
                "currency": "USD",
                "secondary_currency": "BDT",
                "grand_total": Decimal("100.00"),
                "exchange_rate": Decimal("120.00"),
            },
            {"secondary_equivalent": Decimal("12500.00")},
            True,
        ),
        (
            "C05",
            {"currency": "USD"},
            {"base_amount": Decimal("12000.00"), "fx_source": "BB_MID", "fx_date": date(2026, 10, 11)},
            False,
        ),
        ("C05", {"currency": "USD"}, {"base_amount": Decimal("12000.00")}, True),
    ],
)
def test_currency_rules_table(rule_id, inv_patch, ctx_patch, expect_fail):
    reg = _reg()
    inv = Invoice(**inv_patch)
    ctx = RuleContext(**ctx_patch)
    issues = reg.run(inv, ctx, [rule_id])
    assert (len(issues) > 0) is expect_fail
    if expect_fail:
        assert all(i.rule_id == rule_id for i in issues)


def test_c02_checks_money_fields_only_never_tax_rates():
    from app.extraction.normalize import InvoiceTaxLine

    reg = _reg()
    # Tax rate 15.5 (and even INVALID_AMOUNT on tax_lines[0].rate) must not trigger C02
    inv_rate_ok = Invoice(
        currency="BDT",
        subtotal=Decimal("1000.00"),
        tax_lines=[InvoiceTaxLine(label="VAT", rate=Decimal("15.5"), amount=Decimal("155.00"))],
        grand_total=Decimal("1155.00"),
    )
    ctx_rate_norm = RuleContext(norm_flags={"tax_lines[0].rate": ["INVALID_AMOUNT"]})
    assert reg.run(inv_rate_ok, ctx_rate_norm, ["C02"]) == []

    # 3-decimal money amount on BDT (exponent=2) must trigger C02
    inv_bad_money = Invoice(
        currency="BDT",
        subtotal=Decimal("1000.00"),
        tax_lines=[InvoiceTaxLine(label="VAT", rate=Decimal("15"), amount=Decimal("150.123"))],
        grand_total=Decimal("1150.123"),
    )
    issues = reg.run(inv_bad_money, RuleContext(), ["C02"])
    assert len(issues) == 1
    assert issues[0].rule_id == "C02"
    assert "tax_lines[0].amount" in issues[0].fields
    assert "grand_total" in issues[0].fields
