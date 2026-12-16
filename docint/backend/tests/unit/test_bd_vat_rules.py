import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.extraction.normalize import Invoice, InvoiceLineItem, InvoiceTaxLine
from app.rules.core import business_key_for
from app.rules.gstin import gstin_valid
from app.rules.packs.bd_vat import BDVatPack
from app.rules.registry import Issue, Rule, RuleContext, RuleRegistry, verdict_from_issues
from app.rules.runner import validate_invoice

GOLDEN_PATH = Path(__file__).resolve().parents[2] / "evals" / "datasets" / "golden_v0.jsonl"


def _bd_invoice(**overrides) -> Invoice:
    defaults = dict(
        supplier_name="Dhaka Traders",
        supplier_tax_id="0000000000101",
        buyer_tax_id="0000000000202",
        invoice_number="M63/2026/001",
        invoice_date=date(2026, 10, 11),
        currency="BDT",
        subtotal=Decimal("1000.00"),
        line_items=[
            InvoiceLineItem(
                description="Goods",
                taxable_value=Decimal("1000.00"),
                tax_rate=Decimal("15"),
                amount=Decimal("1150.00"),
            )
        ],
        tax_lines=[InvoiceTaxLine(label="VAT", rate=Decimal("15"), amount=Decimal("150.00"))],
        grand_total=Decimal("1150.00"),
    )
    defaults.update(overrides)
    return Invoice(**defaults)


@pytest.mark.parametrize(
    "rule_id, inv_patch, ctx_patch, expect_fail",
    [
        ("B01", {}, {}, False),
        ("B01", {"supplier_tax_id": "12345"}, {}, True),
        ("B01", {"buyer_tax_id": None, "grand_total": Decimal("30000.00")}, {}, True),
        ("B01", {"buyer_tax_id": None, "grand_total": Decimal("10000.00")}, {}, False),
        ("B02", {}, {"ocr_text": "Mushak-6.3 Tax Invoice"}, False),
        ("B02", {}, {"ocr_text": "Commercial Invoice"}, True),
        ("B03", {}, {}, False),
        (
            "B03",
            {
                "line_items": [
                    InvoiceLineItem(
                        taxable_value=Decimal("1000.00"),
                        tax_rate=Decimal("18"),
                        amount=Decimal("1180.00"),
                    )
                ]
            },
            {},
            True,
        ),
        (
            "B04",
            {
                "subtotal": Decimal("1000.00"),
                "tax_lines": [
                    InvoiceTaxLine(label="SD", amount=Decimal("200.00")),
                    InvoiceTaxLine(label="VAT", rate=Decimal("15"), amount=Decimal("180.00")),
                ],
            },
            {},
            False,
        ),
        (
            "B04",
            {
                "subtotal": Decimal("1000.00"),
                "tax_lines": [
                    InvoiceTaxLine(label="SD", amount=Decimal("200.00")),
                    InvoiceTaxLine(label="VAT", rate=Decimal("15"), amount=Decimal("150.00")),
                ],
            },
            {},
            True,
        ),
        ("B05", {}, {"is_tenant_issued": False, "issued_serial_numbers": (1, 3)}, False),
        ("B05", {}, {"is_tenant_issued": True, "issued_serial_numbers": (1, 2, 4)}, True),
        ("B06", {"currency": "BDT"}, {}, False),
        ("B06", {"currency": "USD", "secondary_currency": None}, {}, True),
        ("B06", {"currency": "USD", "secondary_currency": "BDT"}, {}, False),
        (
            "B07",
            {},
            {"qr_payload": {"grand_total": "1150.00", "invoice_number": "M63/2026/001"}, "qr_verified": True},
            False,
        ),
        ("B07", {}, {"qr_payload": {"grand_total": "1150.00"}, "qr_verified": False}, True),
        ("B07", {}, {"qr_payload": {"grand_total": "9999.00"}, "qr_verified": True}, True),
    ],
)
def test_bd_vat_rules_table(rule_id, inv_patch, ctx_patch, expect_fail):
    reg = RuleRegistry()
    for r in BDVatPack().rules():
        reg.register(r)
    inv = _bd_invoice(**inv_patch)
    ctx = RuleContext(jurisdiction="BD-VAT", **ctx_patch)
    issues = reg.run(inv, ctx, [rule_id])
    assert (len(issues) > 0) is expect_fail
    if expect_fail:
        assert all(i.rule_id == rule_id for i in issues)


def _golden_to_invoice(row: dict) -> Invoice:
    f = row["fields"]
    line_sum = sum((Decimal(it["amount"]) for it in row["line_items"]), Decimal("0"))
    grand = Decimal(f["grand_total"])
    tax_amt = grand - line_sum
    if row.get("tax_lines") is not None:
        tax_lines = [
            InvoiceTaxLine(
                label=t.get("label"),
                rate=Decimal(str(t["rate"])) if t.get("rate") is not None else None,
                amount=Decimal(str(t["amount"])) if t.get("amount") is not None else None,
            )
            for t in row["tax_lines"]
        ]
    else:
        tax_lines = [InvoiceTaxLine(label="TAX", amount=tax_amt)] if tax_amt > 0 else []
    # For S09 (wrong_total), keep the true tax (18% of 1500 = 270) so V09 detects 1770 != 1780.
    if row["id"] == "S09":
        tax_lines = [InvoiceTaxLine(label="TAX", amount=Decimal("270.00"))]
    return Invoice(
        supplier_name=f["supplier_name"],
        supplier_tax_id=f["supplier_tax_id"],
        invoice_number=f["invoice_number"],
        invoice_date=date.fromisoformat(f["invoice_date"]),
        currency=f["currency"],
        line_items=[
            InvoiceLineItem(description=it["description"], taxable_value=Decimal(it["amount"]))
            for it in row["line_items"]
        ],
        tax_lines=tax_lines,
        grand_total=grand,
    )


def test_synthetic_rules_s09_s10_s12_s15():
    golden = {
        r["id"]: r
        for r in (json.loads(ln) for ln in GOLDEN_PATH.read_text(encoding="utf-8").splitlines() if ln)
    }

    class _GstCheckPack:
        code = "IN-GST"
        default_currency = "INR"

        def rules(self):
            return [
                Rule(
                    "V02",
                    "hard",
                    lambda inv, ctx: (
                        [Issue("V02", "hard", ("supplier_tax_id",), "Invalid GSTIN check digit")]
                        if inv.supplier_tax_id and not gstin_valid(inv.supplier_tax_id)
                        else []
                    ),
                )
            ]

    def run_id(doc_id: str, existing_keys=frozenset()):
        inv = _golden_to_invoice(golden[doc_id])
        ctx = RuleContext(
            jurisdiction="IN-GST",
            existing_business_keys=existing_keys,
            as_of=date(2026, 11, 1),
        )
        return verdict_from_issues(validate_invoice(inv, ctx, _GstCheckPack()))["flags"]

    assert run_id("S01") == []
    assert run_id("S09") == ["V09"]
    assert run_id("S10") == ["V02"]
    assert run_id("S15") == ["V21"]

    s01_key = business_key_for(_golden_to_invoice(golden["S01"]), "IN-GST")
    assert run_id("S12", existing_keys=frozenset({s01_key})) == ["V14"]


def _sample_text(sid: str) -> str:
    from app.reading.digital_pdf import read_digital_pdf

    pdf_path = Path(__file__).resolve().parents[3] / "data" / "samples" / f"{sid}.pdf"
    return read_digital_pdf(pdf_path).to_numbered_text()


def _load_golden_row(sid: str) -> dict:
    for line in GOLDEN_PATH.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["id"] == sid:
            return row
    raise KeyError(sid)


def test_bd_vat_s16_bad_bin_raises_only_b01():
    inv = _golden_to_invoice(_load_golden_row("S16"))
    inv.subtotal = Decimal("2000.00")
    inv.line_items = [
        InvoiceLineItem(
            description="Sample goods",
            taxable_value=Decimal("2000.00"),
            tax_rate=Decimal("15"),
            amount=Decimal("2300.00"),
        )
    ]
    ctx = RuleContext(jurisdiction="BD-VAT", ocr_text=_sample_text("S16"))
    issues = validate_invoice(inv, ctx, BDVatPack())
    assert {i.rule_id for i in issues} == {"B01"}


def test_bd_vat_s17_missing_mushak_raises_only_b02():
    inv = _golden_to_invoice(_load_golden_row("S17"))
    inv.subtotal = Decimal("2000.00")
    inv.line_items = [
        InvoiceLineItem(
            description="Sample goods",
            taxable_value=Decimal("2000.00"),
            tax_rate=Decimal("15"),
            amount=Decimal("2300.00"),
        )
    ]
    ctx = RuleContext(jurisdiction="BD-VAT", ocr_text=_sample_text("S17"))
    issues = validate_invoice(inv, ctx, BDVatPack())
    assert {i.rule_id for i in issues} == {"B02"}
    assert all(i.severity == "soft" for i in issues)


def test_bd_vat_s18_wrong_vat_raises_only_b03():
    inv = _golden_to_invoice(_load_golden_row("S18"))
    # Grand total in S18 is 1100.00, matching subtotal (1000.00) + wrong VAT (100.00), so V09 does not fire.
    inv.subtotal = Decimal("1000.00")
    inv.line_items = [
        InvoiceLineItem(
            description="Sample goods",
            taxable_value=Decimal("1000.00"),
            tax_rate=Decimal("15"),
            amount=Decimal("1000.00"),
        )
    ]
    inv.tax_lines = [InvoiceTaxLine(label="VAT", rate=Decimal("15"), amount=Decimal("100.00"))]
    ctx = RuleContext(jurisdiction="BD-VAT", ocr_text=_sample_text("S18"))
    issues = validate_invoice(inv, ctx, BDVatPack())
    assert {i.rule_id for i in issues} == {"B03"}


def test_b03_reports_not_evaluated_when_rate_missing():
    inv = _golden_to_invoice(_load_golden_row("S05"))
    inv.tax_lines = [InvoiceTaxLine(label="VAT", rate=None, amount=Decimal("3000.00"))]
    ctx = RuleContext(jurisdiction="BD-VAT", ocr_text=_sample_text("S05"))
    issues = validate_invoice(inv, ctx, BDVatPack())
    b03 = [i for i in issues if i.rule_id == "B03"]
    assert len(b03) == 1
    assert b03[0].severity == "not_evaluated"
    assert "not evaluated" in b03[0].message.lower()

    from app.rules.registry import verdict_from_issues

    verdict = verdict_from_issues(b03)
    assert verdict["flags"] == ["B03"]
    assert verdict["hard"] is False


def test_clean_bd_samples_raise_no_b02():
    for sid in ("S05", "S06", "S14"):
        inv = _golden_to_invoice(_load_golden_row(sid))
        inv.document_kind = "TAX INVOICE"
        ctx = RuleContext(jurisdiction="BD-VAT", ocr_text=_sample_text(sid))
        issues = validate_invoice(inv, ctx, BDVatPack())
        assert "B02" not in {i.rule_id for i in issues}, sid


def test_every_tax_line_either_evaluates_or_reports_not_evaluated():
    ctx_s05 = RuleContext(jurisdiction="BD-VAT", ocr_text=_sample_text("S05"))
    for label in ("VAT", "ভ্যাট", "Value Added Tax"):
        inv = _golden_to_invoice(_load_golden_row("S05"))
        inv.subtotal = Decimal("20000.00")
        inv.tax_lines = [InvoiceTaxLine(label=label, rate=Decimal("15"), amount=Decimal("3000.00"))]
        assert validate_invoice(inv, ctx_s05, BDVatPack()) == []

    # Unrecognized label, missing rate/amount/subtotal -> not_evaluated (never silent pass)
    bad_cases = [
        InvoiceTaxLine(label="Unknown Duty", rate=Decimal("15"), amount=Decimal("3000.00")),
        InvoiceTaxLine(label="ভ্যাট", rate=None, amount=Decimal("3000.00")),
        InvoiceTaxLine(label="Value Added Tax", rate=Decimal("15"), amount=None),
    ]
    for tl in bad_cases:
        inv = _golden_to_invoice(_load_golden_row("S05"))
        inv.subtotal = Decimal("20000.00")
        inv.tax_lines = [tl]
        issues = validate_invoice(inv, ctx_s05, BDVatPack())
        assert any(i.rule_id == "B03" and i.severity == "not_evaluated" for i in issues), tl

    inv_no_sub = _golden_to_invoice(_load_golden_row("S05"))
    inv_no_sub.subtotal = None
    inv_no_sub.tax_lines = [InvoiceTaxLine(label="VAT", rate=Decimal("15"), amount=Decimal("3000.00"))]
    issues_no_sub = validate_invoice(
        inv_no_sub, RuleContext(jurisdiction="BD-VAT", ocr_text=_sample_text("S05")), BDVatPack()
    )
    assert any(i.rule_id == "B03" and i.severity == "not_evaluated" for i in issues_no_sub)


def test_b01_tk_40000_receipt_without_buyer_bin_is_soft_not_hard():
    inv = _bd_invoice(buyer_tax_id=None, grand_total=Decimal("40000.00"))
    ctx = RuleContext(jurisdiction="BD-VAT")
    issues = [i for i in validate_invoice(inv, ctx, BDVatPack()) if i.rule_id == "B01"]
    assert len(issues) == 1
    assert issues[0].severity == "soft"
    assert "25000" in issues[0].message
