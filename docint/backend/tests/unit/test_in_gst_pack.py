"""Unit tests for the M11.4 IN-GST jurisdiction pack (V01-V05, V08, V12, V13, V17)."""

from datetime import date
from decimal import Decimal

from app.extraction.normalize import Invoice, InvoiceLineItem, InvoiceTaxLine
from app.rules.packs.in_gst import INGstPack
from app.rules.registry import RuleContext
from app.rules.runner import validate_invoice

VALID_SUPPLIER_GSTIN = "27AAAPS1234C1Z7"  # MH (27) + AAAPS1234C + check digit 7
VALID_BUYER_MH_GSTIN = "27AAAPB5678D1ZY"
VALID_BUYER_KA_GSTIN = "29AAAPB5678D1ZU"


def _base_intra_invoice() -> Invoice:
    return Invoice(
        document_kind="tax_invoice",
        supplier_name="Mumbai Supplier",
        supplier_tax_id=VALID_SUPPLIER_GSTIN,
        supplier_pan="AAAPS1234C",
        buyer_name="Mumbai Buyer",
        buyer_tax_id=VALID_BUYER_MH_GSTIN,
        invoice_number="INV/26-27/001",
        invoice_date=date(2026, 10, 21),
        place_of_supply="27-Maharashtra",
        currency="INR",
        line_items=[
            InvoiceLineItem(description="Goods", item_code="8471", amount=Decimal("1000.00"))
        ],
        subtotal=Decimal("1000.00"),
        tax_lines=[
            InvoiceTaxLine(label="CGST", rate=Decimal("9"), amount=Decimal("90.00")),
            InvoiceTaxLine(label="SGST", rate=Decimal("9"), amount=Decimal("90.00")),
        ],
        grand_total=Decimal("1180.00"),
    )


def test_in_gst_pack_valid_intra_state_passes():
    pack = INGstPack()
    assert pack.fiscal_year(date(2026, 10, 21)) == "2026-27"
    assert pack.fiscal_year(date(2026, 3, 31)) == "2025-26"

    inv = _base_intra_invoice()
    ctx = RuleContext(
        jurisdiction="IN-GST",
        vat_rates=frozenset({Decimal("9"), Decimal("18")}),
        qr_payload={
            "supplier_gstin": VALID_SUPPLIER_GSTIN,
            "invoice_number": "INV/26-27/001",
            "invoice_date": "2026-10-21",
            "grand_total": "1180.00",
        },
    )
    issues = validate_invoice(inv, ctx, pack)
    assert issues == []


def test_in_gst_pack_flags_v01_v02_v03_v04_v05_v08_v12_v13_v17():
    pack = INGstPack()
    inv = Invoice(
        document_kind="tax_invoice",
        supplier_name="Bad Supplier",
        supplier_tax_id="98AAAPS1234C1Z0",  # invalid state code 98 + wrong check digit
        supplier_pan="WRONG1234P",  # V04
        buyer_name="Buyer",
        buyer_tax_id="BADGSTIN",  # V01
        invoice_number="INV-TOO-LONG-FOR-RULE-46",  # V12 (>16 chars)
        invoice_date=date(2026, 10, 21),
        place_of_supply="27-Maharashtra",
        currency="INR",
        line_items=[
            InvoiceLineItem(description="Bad HSN", item_code="123", amount=Decimal("1000.00"))  # V13
        ],
        subtotal=Decimal("1000.00"),
        tax_lines=[
            InvoiceTaxLine(label="CGST", rate=Decimal("7"), amount=Decimal("70.00")),
            InvoiceTaxLine(label="SGST", rate=Decimal("7"), amount=Decimal("70.00")),
        ],
        grand_total=Decimal("1140.00"),
    )
    ctx = RuleContext(
        jurisdiction="IN-GST",
        vat_rates=frozenset({Decimal("5"), Decimal("9"), Decimal("12"), Decimal("18")}),
        qr_payload={"grand_total": "9999.00"},  # V17
    )
    rule_ids = {i.rule_id for i in validate_invoice(inv, ctx, pack)}
    assert {"V01", "V02", "V03", "V04", "V05", "V08", "V12", "V13", "V17"}.issubset(rule_ids)
