from datetime import date
from decimal import Decimal

import pytest

from app.extraction.normalize import Invoice, normalize_invoice
from app.extraction.schema_llm import FieldRef, InvoiceRaw, LineItemRaw
from app.money.currency import currency_exponent, resolve_currency
from app.money.dates import parse_date


@pytest.mark.parametrize("printed, jurisdiction, expected_code, expected_flag", [
    ("BDT", "GENERIC", "BDT", None),
    ("৳", "GENERIC", "BDT", None),
    ("Tk.", "GENERIC", "BDT", None),
    ("₹", "GENERIC", "INR", None),
    ("USD", "GENERIC", "USD", None),
    ("US$", "GENERIC", "USD", None),
    ("$", "GENERIC", None, "AMBIGUOUS_CURRENCY"),
    ("$", "BD-VAT", None, "AMBIGUOUS_CURRENCY"),
    ("Rs", "GENERIC", None, "AMBIGUOUS_CURRENCY"),
    ("Rs.", "BD-VAT", None, "AMBIGUOUS_CURRENCY"),
    ("Rs.", "IN-GST", "INR", None),
    ("USD $", "GENERIC", "USD", None),
    (None, "BD-VAT", "BDT", None),
    (None, "GENERIC", None, "MISSING_CURRENCY"),
])
def test_currency_resolution(printed, jurisdiction, expected_code, expected_flag):
    res = resolve_currency(printed, jurisdiction=jurisdiction)
    assert res.code == expected_code
    assert res.flag == expected_flag
    assert currency_exponent("JPY") == 0
    assert currency_exponent("KWD") == 3
    assert currency_exponent("BDT") == 2


@pytest.mark.parametrize("raw, jurisdiction, expected_date, expected_flag", [
    ("2026-10-11", "GENERIC", date(2026, 10, 11), None),
    ("03/10/2026", "BD-VAT", date(2026, 10, 3), None),
    ("০৩/১০/২০২৬", "BD-VAT", date(2026, 10, 3), None),
    ("03/10/2026", "IN-GST", date(2026, 10, 3), None),
    ("03/04/2026", "GENERIC", date(2026, 4, 3), "AMBIGUOUS_DATE (2026-04-03 [dd/mm] or 2026-03-04 [mm/dd])"),
    ("03/10/2026", "BD-VAT", date(2026, 10, 3), None),
    ("12/11/2026", "BD-VAT", date(2026, 11, 12), None),
    (
        "03/10/2026",
        "GENERIC",
        date(2026, 10, 3),
        "AMBIGUOUS_DATE (2026-10-03 [dd/mm] or 2026-03-10 [mm/dd])",
    ),
    (
        "12/11/2026",
        "GENERIC",
        date(2026, 11, 12),
        "AMBIGUOUS_DATE (2026-11-12 [dd/mm] or 2026-12-11 [mm/dd])",
    ),
    ("25/04/2026", "GENERIC", date(2026, 4, 25), None),
    ("04/25/2026", "GENERIC", date(2026, 4, 25), None),
    ("11 Oct 2026", "GENERIC", date(2026, 10, 11), None),
    ("03/10/26", "BD-VAT", None, "AMBIGUOUS_DATE"),
    ("31/02/2026", "BD-VAT", None, "INVALID_DATE"),
])
def test_date_normalisation(raw, jurisdiction, expected_date, expected_flag):
    dt, flag = parse_date(raw, jurisdiction=jurisdiction)
    assert dt == expected_date
    assert flag == expected_flag


def test_normalize_invoice_strict_domain_model():
    kwargs = {f: FieldRef() for f in InvoiceRaw.model_fields if f not in ("line_items", "tax_lines")}
    kwargs["supplier_name"] = FieldRef(value="Dhaka Traders", evidence=["p1.1"])
    kwargs["invoice_number"] = FieldRef(value="M63/2026/001", evidence=["p1.3"])
    kwargs["invoice_date"] = FieldRef(value="১১/১০/২০২৬", evidence=["p1.4"])
    kwargs["currency"] = FieldRef(value="৳", evidence=["p1.5"])
    kwargs["grand_total"] = FieldRef(value="৳ ১,২৩,৪৫৬.৫০", evidence=["p1.9"])

    item_kwargs = {f: FieldRef() for f in LineItemRaw.model_fields}
    item_kwargs["description"] = FieldRef(value="Goods", evidence=["p1.7"])
    item_kwargs["amount"] = FieldRef(value="Tk. 1,07,353.48", evidence=["p1.7"])

    raw = InvoiceRaw(**kwargs, line_items=[LineItemRaw(**item_kwargs)], tax_lines=[])
    res = normalize_invoice(raw, jurisdiction="BD-VAT")

    assert isinstance(res.invoice, Invoice)
    assert res.flags == {"subtotal": ["DERIVED_SUBTOTAL"]}
    assert res.invoice.subtotal == Decimal("107353.48")
    assert res.invoice.currency == "BDT"
    assert res.invoice.invoice_date == date(2026, 10, 11)
    assert res.invoice.grand_total == Decimal("123456.50")
    assert res.invoice.line_items[0].amount == Decimal("107353.48")


def test_normalize_invoice_flags_ambiguous_currency_and_date():
    kwargs = {f: FieldRef() for f in InvoiceRaw.model_fields if f not in ("line_items", "tax_lines")}
    kwargs["currency"] = FieldRef(value="$", evidence=["p1.5"])
    kwargs["invoice_date"] = FieldRef(value="03/04/2026", evidence=["p1.4"])
    raw = InvoiceRaw(**kwargs, line_items=[], tax_lines=[])

    res = normalize_invoice(raw, jurisdiction="GENERIC")
    assert res.invoice.currency is None
    assert res.invoice.invoice_date == date(2026, 4, 3)
    assert "AMBIGUOUS_CURRENCY" in res.flags["currency"]
    assert res.flags["invoice_date"][0].startswith("AMBIGUOUS_DATE")
    assert "2026-04-03" in res.flags["invoice_date"][0]
    assert "2026-03-04" in res.flags["invoice_date"][0]


def test_normalize_derives_rate_from_tax_label_and_keeps_evidence():
    from app.extraction.evidence import check_extraction_evidence
    from app.extraction.schema_llm import TaxLineRaw
    from app.reading.types import OcrDoc, OcrLine

    kwargs = {f: FieldRef() for f in InvoiceRaw.model_fields if f not in ("line_items", "tax_lines")}
    kwargs["currency"] = FieldRef(value="BDT", evidence=["p1.1"])
    raw = InvoiceRaw(
        **kwargs,
        line_items=[],
        tax_lines=[
            TaxLineRaw(
                label=FieldRef(value="VAT 15%", evidence=["p1.12"]),
                rate=FieldRef(value=None, evidence=[]),
                amount=FieldRef(value="3,000.00", evidence=["p1.12"]),
            )
        ],
    )
    res = normalize_invoice(raw, jurisdiction="BD-VAT")
    assert res.flags == {}
    assert len(res.invoice.tax_lines) == 1
    assert res.invoice.tax_lines[0].label == "VAT"
    assert res.invoice.tax_lines[0].rate == Decimal("15")
    assert res.invoice.tax_lines[0].amount == Decimal("3000.00")

    ocr = OcrDoc(
        page_count=1,
        source="text_layer",
        lines=[
            OcrLine(
                page=1,
                line_id="p1.1",
                text="Currency: BDT",
                bbox=(0.0, 0.0, 1.0, 0.1),
                conf=0.99,
                source="text_layer",
            ),
            OcrLine(
                page=1,
                line_id="p1.12",
                text="VAT 15%: 3,000.00",
                bbox=(0.0, 0.2, 1.0, 0.3),
                conf=0.99,
                source="text_layer",
            ),
        ],
    )
    ev = check_extraction_evidence(raw, ocr)
    assert [b["line_id"] for b in ev["tax_lines[0].label"].boxes] == ["p1.12"]
    assert [b["line_id"] for b in ev["tax_lines[0].rate"].boxes] == ["p1.12"]
    assert ev["tax_lines[0].rate"].flags == ()


def test_normalize_derives_rate_from_tax_label_variants_and_bengali():
    from app.extraction.schema_llm import TaxLineRaw

    cases = [
        ("VAT (15%)", "VAT", Decimal("15")),
        ("VAT 15 %", "VAT", Decimal("15")),
        ("VAT 15.0%", "VAT", Decimal("15.0")),
        ("VAT ১৫%", "VAT", Decimal("15")),
        ("ভ্যাট ১৫%", "ভ্যাট", Decimal("15")),
    ]
    kwargs = {f: FieldRef() for f in InvoiceRaw.model_fields if f not in ("line_items", "tax_lines")}
    kwargs["currency"] = FieldRef(value="BDT", evidence=["p1.1"])
    for raw_label, want_label, want_rate in cases:
        raw = InvoiceRaw(
            **kwargs,
            line_items=[],
            tax_lines=[
                TaxLineRaw(
                    label=FieldRef(value=raw_label, evidence=["p1.12"]),
                    rate=FieldRef(value=None, evidence=[]),
                    amount=FieldRef(value="3000.00", evidence=["p1.12"]),
                )
            ],
        )
        res = normalize_invoice(raw, jurisdiction="BD-VAT")
        assert res.invoice.tax_lines[0].label == want_label, raw_label
        assert res.invoice.tax_lines[0].rate == want_rate, raw_label


def test_normalize_tax_rate_percent_variants_with_or_without_label_pct():
    from app.extraction.schema_llm import TaxLineRaw

    kwargs = {f: FieldRef() for f in InvoiceRaw.model_fields if f not in ("line_items", "tax_lines")}
    kwargs["currency"] = FieldRef(value="BDT", evidence=["p1.1"])
    for raw_label in ("VAT 15%", "VAT"):
        for raw_rate in ("15%", "15 %", "15.0%", "১৫%", "15"):
            raw = InvoiceRaw(
                **kwargs,
                line_items=[],
                tax_lines=[
                    TaxLineRaw(
                        label=FieldRef(value=raw_label, evidence=["p1.12"]),
                        rate=FieldRef(value=raw_rate, evidence=["p1.12"]),
                        amount=FieldRef(value="3000.00", evidence=["p1.12"]),
                    )
                ],
            )
            res = normalize_invoice(raw, jurisdiction="BD-VAT")
            assert res.invoice.tax_lines[0].label == "VAT"
            assert res.invoice.tax_lines[0].rate == Decimal("15")
            assert res.flags == {}


def test_normalize_mushak_taxable_value_sets_amount_and_derives_subtotal():
    from app.extraction.evidence import check_extraction_evidence
    from app.extraction.schema_llm import TaxLineRaw
    from app.reading.types import OcrDoc, OcrLine

    kwargs = {f: FieldRef() for f in InvoiceRaw.model_fields if f not in ("line_items", "tax_lines")}
    kwargs["currency"] = FieldRef(value="BDT", evidence=["p1.9"])
    kwargs["grand_total"] = FieldRef(value="BDT 23,000.00", evidence=["p1.13"])
    item_kwargs = {f: FieldRef() for f in LineItemRaw.model_fields}
    item_kwargs["description"] = FieldRef(value="Sample goods", evidence=["p1.11"])
    item_kwargs["taxable_value"] = FieldRef(value="20,000.00", evidence=["p1.11"])
    item_kwargs["amount"] = FieldRef(value=None, evidence=[])

    raw = InvoiceRaw(
        **kwargs,
        line_items=[LineItemRaw(**item_kwargs)],
        tax_lines=[
            TaxLineRaw(
                label=FieldRef(value="VAT 15%", evidence=["p1.12"]),
                rate=FieldRef(value=None, evidence=[]),
                amount=FieldRef(value="3,000.00", evidence=["p1.12"]),
            )
        ],
    )
    res = normalize_invoice(raw, jurisdiction="BD-VAT")
    assert res.invoice.line_items[0].amount == Decimal("20000.00")
    assert res.invoice.subtotal == Decimal("20000.00")
    assert res.flags == {"subtotal": ["DERIVED_SUBTOTAL"]}

    ocr = OcrDoc(
        page_count=1,
        source="text_layer",
        lines=[
            OcrLine(
                page=1,
                line_id="p1.9",
                text="Currency: BDT",
                bbox=(0.0, 0.1, 1.0, 0.2),
                conf=0.99,
                source="text_layer",
            ),
            OcrLine(
                page=1,
                line_id="p1.11",
                text="Sample goods | 25 | 800.00 | 0.00 | 20,000.00",
                bbox=(0.0, 0.3, 1.0, 0.4),
                conf=0.99,
                source="text_layer",
            ),
            OcrLine(
                page=1,
                line_id="p1.12",
                text="VAT 15%: 3,000.00",
                bbox=(0.0, 0.4, 1.0, 0.5),
                conf=0.99,
                source="text_layer",
            ),
            OcrLine(
                page=1,
                line_id="p1.13",
                text="Grand Total: BDT 23,000.00",
                bbox=(0.0, 0.5, 1.0, 0.6),
                conf=0.99,
                source="text_layer",
            ),
        ],
    )
    ev = check_extraction_evidence(raw, ocr)
    assert [b["line_id"] for b in ev["line_items[0].amount"].boxes] == ["p1.11"]
    assert ev["line_items[0].amount"].flags == ()


def test_ambiguous_dates_bd_vat_vs_generic():
    kwargs = {f: FieldRef() for f in InvoiceRaw.model_fields if f not in ("line_items", "tax_lines")}
    kwargs["currency"] = FieldRef(value="BDT", evidence=["p1.1"])
    for raw_date, want_bd, want_alt in (
        ("03/10/2026", date(2026, 10, 3), date(2026, 3, 10)),
        ("12/11/2026", date(2026, 11, 12), date(2026, 12, 11)),
    ):
        raw_bd = InvoiceRaw(
            **{
                **kwargs,
                "line_items": [],
                "tax_lines": [],
                "invoice_date": FieldRef(value=raw_date, evidence=["p1.2"]),
            }
        )
        bd_res = normalize_invoice(raw_bd, jurisdiction="BD-VAT")
        assert bd_res.invoice.invoice_date == want_bd
        assert "invoice_date" not in bd_res.flags

        raw_gen = InvoiceRaw(
            **{
                **kwargs,
                "line_items": [],
                "tax_lines": [],
                "invoice_date": FieldRef(value=raw_date, evidence=["p1.2"]),
            }
        )
        gen_res = normalize_invoice(raw_gen, jurisdiction="GENERIC")
        assert gen_res.invoice.invoice_date == want_bd
        flag = gen_res.flags["invoice_date"][0]
        assert flag.startswith("AMBIGUOUS_DATE")
        assert want_bd.isoformat() in flag
        assert want_alt.isoformat() in flag
