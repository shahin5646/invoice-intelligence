from datetime import date
from decimal import Decimal

from app.extraction.normalize import Invoice
from app.reading.types import OcrDoc, OcrLine
from app.rules.packs import detect_jurisdiction
from app.rules.packs.bd_vat import BDVatPack
from app.rules.packs.generic import GenericPack
from app.rules.registry import Issue, Rule, RuleContext, RuleRegistry, verdict_from_issues


def test_rules_registry_runs_pure_rules_and_builds_verdict():
    reg = RuleRegistry()
    reg.register(
        Rule(
            rule_id="T01",
            severity="hard",
            fn=lambda inv, ctx: (
                [Issue("T01", "hard", ("grand_total",), "missing total")]
                if inv.grand_total is None
                else []
            ),
        )
    )
    reg.register(
        Rule(
            rule_id="V14",
            severity="hard",
            fn=lambda inv, ctx: [Issue("V14", "hard", ("invoice_number",), "duplicate")]
            if inv.invoice_number in ctx.existing_invoice_numbers
            else [],
        )
    )

    issues = reg.run(
        Invoice(invoice_number="INV-1", grand_total=None),
        RuleContext(existing_invoice_numbers=frozenset({"INV-1"})),
    )
    verdict = verdict_from_issues(issues)
    assert verdict == {"flags": ["T01", "V14"], "hard": True, "needs_approver": True}


def test_rules_bd_vat_and_generic_packs():
    bd = BDVatPack()
    gen = GenericPack()

    assert bd.code == "BD-VAT" and bd.default_currency == "BDT"
    assert gen.code == "GENERIC" and gen.default_currency is None

    # July-June fiscal year in Bangladesh vs calendar year in GENERIC
    assert bd.fiscal_year(date(2026, 10, 11)) == "2026-27"
    assert bd.fiscal_year(date(2026, 6, 30)) == "2025-26"
    assert gen.fiscal_year(date(2026, 10, 11)) == "2026"

    assert bd.normalise_tax_id("০০০০-০০০০-০০১০১") == "0000000000101"
    assert Decimal("15") in bd.tax_rate_set(date(2026, 10, 11))
    assert bd.expected_tax_lines(Invoice()) == ["VAT"]

    bd_ocr = OcrDoc(
        lines=[
            OcrLine(1, "p1.1", "Mushak-6.3 Tax Invoice", (0.1, 0.1, 0.5, 0.2), 0.99, "text_layer"),
            OcrLine(
                1, "p1.2", "BIN: 0000000000101 Dhaka Bangladesh", (0.1, 0.2, 0.6, 0.3), 0.99, "text_layer"
            ),
        ],
        page_count=1,
        source="text_layer",
    )
    assert detect_jurisdiction(bd_ocr).code == "BD-VAT"

    unknown_ocr = OcrDoc(
        lines=[OcrLine(1, "p1.1", "Sample Receipt 123", (0.1, 0.1, 0.5, 0.2), 0.99, "text_layer")],
        page_count=1,
        source="text_layer",
    )
    assert detect_jurisdiction(unknown_ocr).code == "GENERIC"
