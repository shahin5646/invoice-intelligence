from app.api.batch_helpers import assess_batch_row

_FULL_DATA = {
    "supplier_name": "Demo Co",
    "supplier_tax_id": "0000000000101",
    "invoice_number": "INV-1",
    "invoice_date": "2026-11-02",
    "currency": "BDT",
    "grand_total": "2300.00",
}
_HIGH_SIG = {"confidence": 0.95}


def test_attention_reason_prefers_b01_b02_b03_over_v21():
    v21 = {"rule_id": "V21", "severity": "hard", "fields": ["invoice_date"], "message": "missing"}
    b01 = {"rule_id": "B01", "severity": "hard", "fields": ["supplier_tax_id"], "message": "BIN"}
    b02 = {"rule_id": "B02", "severity": "soft", "fields": ["document_kind"], "message": "Mushak"}
    b03 = {"rule_id": "B03", "severity": "hard", "fields": ["tax_lines[0].amount"], "message": "VAT"}

    assert assess_batch_row(
        status="NEEDS_REVIEW", doc_type="invoice", data=_FULL_DATA, signals=_HIGH_SIG, issues=[v21, b01]
    )["refusal_reason"] == "hard flag B01"
    assert assess_batch_row(
        status="NEEDS_REVIEW", doc_type="invoice", data=_FULL_DATA, signals=_HIGH_SIG, issues=[v21, b02]
    )["refusal_reason"] == "soft flag B02"
    assert assess_batch_row(
        status="NEEDS_REVIEW", doc_type="invoice", data=_FULL_DATA, signals=_HIGH_SIG, issues=[v21, b03]
    )["refusal_reason"] == "hard flag B03"


def test_attention_reason_shows_missing_fields_when_v21_is_sole_reason():
    v21 = {
        "rule_id": "V21",
        "severity": "hard",
        "fields": ["invoice_date", "grand_total"],
        "message": "missing",
    }
    res = assess_batch_row(
        status="NEEDS_REVIEW",
        doc_type="invoice",
        data={**_FULL_DATA, "invoice_date": None, "grand_total": None},
        signals=_HIGH_SIG,
        issues=[v21],
    )
    assert res["refusal_reason"] == "hard flag V21 (missing invoice_date, grand_total)"


def test_clean_matches_v21_jurisdiction_required_fields():
    usd_no_tax_id = {
        "supplier_name": "US Vendor LLC",
        "supplier_tax_id": None,
        "invoice_number": "INV-USD-1",
        "invoice_date": "2026-10-03",
        "currency": "USD",
        "grand_total": "150.00",
    }
    generic_res = assess_batch_row(
        status="NEEDS_REVIEW",
        doc_type="invoice",
        jurisdiction="GENERIC",
        data=usd_no_tax_id,
        signals=_HIGH_SIG,
        issues=[],
    )
    assert generic_res["is_clean"] is True
    assert generic_res["refusal_reason"] is None

    bd_res = assess_batch_row(
        status="NEEDS_REVIEW",
        doc_type="invoice",
        jurisdiction="BD-VAT",
        data=usd_no_tax_id,
        signals=_HIGH_SIG,
        issues=[],
    )
    assert bd_res["is_clean"] is False
    assert bd_res["refusal_reason"] == "missing supplier_tax_id"
