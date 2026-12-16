"""Unit tests for ExportSink protocol and spreadsheet-safe CSV rendering."""

import csv
import io
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal

from app.exports import ExportSink, render_approved_csv, render_approved_xlsx, safe_csv_cell
from app.extraction.normalize import InvoiceTaxLine


def test_export_sink_protocol_contract():
    class DummySink:
        name = "dummy"

        async def exists(self, idempotency_key: str) -> str | None:
            return None

        async def publish(self, payload: dict, idempotency_key: str) -> str:
            return "ext-1"

    assert isinstance(DummySink(), ExportSink)


def test_export_csv_formula_neutralisation():
    for bad in ("=SUM(A1:A2)", "+1+1", "-2+3", "@cmd", "\tcmd", "\rcmd"):
        assert safe_csv_cell(bad) == f"'{bad}"
    assert safe_csv_cell("1000.00") == "1000.00"
    assert safe_csv_cell(None) == ""

    csv_text = render_approved_csv(
        [
            {
                "document_id": "doc-1",
                "jurisdiction": "BD-VAT",
                "currency": "BDT",
                "data": {
                    "invoice_number": "INV-1",
                    "invoice_date": "2026-12-01",
                    "supplier_name": "=HYPERLINK(\"http://evil\")",
                    "supplier_tax_id": "1234567890101",
                    "buyer_name": "Buyer",
                    "currency": "BDT",
                    "subtotal": "1000.00",
                    "tax_lines": [
                        InvoiceTaxLine(
                            label="VAT", rate=Decimal("15"), amount=Decimal("150.00")
                        ).model_dump(mode="json")
                    ],
                    "grand_total": "1150.00",
                },
            }
        ]
    )
    rows = list(csv.reader(io.StringIO(csv_text)))
    assert len(rows) == 2
    assert rows[1][3].startswith("'=")
    assert rows[1][8] == "150.00"
    assert rows[1][9] == "1150.00"


def test_export_xlsx_formula_neutralisation_and_numeric_cells():
    xlsx_bytes = render_approved_xlsx(
        [
            {
                "document_id": "doc-1",
                "jurisdiction": "BD-VAT",
                "currency": "BDT",
                "data": {
                    "invoice_number": "INV-1",
                    "invoice_date": "2026-12-01",
                    "supplier_name": "=CMD('calc')",
                    "supplier_tax_id": "1234567890101",
                    "buyer_name": "Buyer",
                    "currency": "BDT",
                    "subtotal": "1000.00",
                    "tax_lines": [
                        InvoiceTaxLine(
                            label="VAT", rate=Decimal("15"), amount=Decimal("150.00")
                        ).model_dump(mode="json")
                    ],
                    "grand_total": "1150.00",
                },
            }
        ]
    )
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
    root = ET.fromstring(sheet_xml)
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    cells = {c.attrib["r"]: c for c in root.findall(".//s:c", ns)}

    # Formula text cell is inlineStr and prefixed with '
    assert cells["D2"].attrib["t"] == "inlineStr"
    assert cells["D2"].find(".//s:t", ns).text == "'=CMD('calc')"

    # Numeric cells have no string type and carry <v>
    assert "t" not in cells["H2"].attrib
    assert cells["H2"].find("s:v", ns).text == "1000.00"
    assert "t" not in cells["I2"].attrib
    assert cells["I2"].find("s:v", ns).text == "150.00"
    assert "t" not in cells["J2"].attrib
    assert cells["J2"].find("s:v", ns).text == "1150.00"


def test_export_vat_invoice_subtotal_tax_total_and_grand_total():
    rows = [
        {
            "document_id": "doc-s05",
            "jurisdiction": "BD-VAT",
            "currency": "BDT",
            "data": {
                "invoice_number": "SYN/26-27/0005",
                "invoice_date": "2026-10-11",
                "supplier_name": "Sample Supplier 05 (fictional)",
                "supplier_tax_id": "0000000000101",
                "buyer_name": None,
                "currency": "BDT",
                "subtotal": "20000.00",
                "tax_lines": [
                    InvoiceTaxLine(
                        label="VAT", rate=Decimal("15"), amount=Decimal("3000.00")
                    ).model_dump(mode="json")
                ],
                "grand_total": "23000.00",
            },
        }
    ]
    parsed = list(csv.reader(io.StringIO(render_approved_csv(rows))))
    assert parsed[1][7] == "20000.00"
    assert parsed[1][8] == "3000.00"
    assert parsed[1][9] == "23000.00"

    xlsx_bytes = render_approved_xlsx(rows)
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
    root = ET.fromstring(sheet_xml)
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    cells = {c.attrib["r"]: c for c in root.findall(".//s:c", ns)}
    assert cells["H2"].find("s:v", ns).text == "20000.00"
    assert cells["I2"].find("s:v", ns).text == "3000.00"
    assert cells["J2"].find("s:v", ns).text == "23000.00"


def test_export_xlsx_styles_widths_freeze_pane_and_line_items_sheet():
    xlsx_bytes = render_approved_xlsx(
        [
            {
                "document_id": "doc-styled",
                "jurisdiction": "BD-VAT",
                "currency": "BDT",
                "data": {
                    "invoice_number": "INV-99",
                    "invoice_date": "2026-12-01",
                    "supplier_name": "Acme Traders",
                    "supplier_tax_id": "0000000000101",
                    "buyer_name": "Buyer Co",
                    "currency": "BDT",
                    "subtotal": "20000.00",
                    "tax_lines": [{"label": "VAT", "rate": "15", "amount": "3000.00"}],
                    "grand_total": "23000.00",
                    "line_items": [
                        {
                            "description": "Steel Rod",
                            "quantity": "10",
                            "rate": "2000.00",
                            "discount": "0.00",
                            "amount": "20000.00",
                        }
                    ],
                },
            }
        ]
    )
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
        wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
        styles_xml = zf.read("xl/styles.xml").decode("utf-8")
        sheet1_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        sheet2_xml = zf.read("xl/worksheets/sheet2.xml").decode("utf-8")

    wb_root = ET.fromstring(wb_xml)
    sheets = [el.attrib["name"] for el in wb_root.findall(".//s:sheet", ns)]
    assert sheets == ["Approved", "Line Items"]
    assert 'numFmtId="4"' in styles_xml

    s1 = ET.fromstring(sheet1_xml)
    pane = s1.find(".//s:pane", ns)
    assert pane is not None and pane.attrib["ySplit"] == "1" and pane.attrib["state"] == "frozen"
    assert s1.find(".//s:autoFilter", ns).attrib["ref"] == "A1:K2"
    cols = s1.findall(".//s:col", ns)
    assert len(cols) == 11
    assert float(cols[0].attrib["width"]) >= 36
    s1_cells = {c.attrib["r"]: c for c in s1.findall(".//s:c", ns)}
    assert s1_cells["H2"].attrib["s"] == "6"

    s2 = ET.fromstring(sheet2_xml)
    s2_cells = {c.attrib["r"]: c for c in s2.findall(".//s:c", ns)}
    assert s2_cells["E2"].find(".//s:t", ns).text == "Steel Rod"
    assert s2_cells["I2"].find("s:v", ns).text == "20000.00"
    assert s2_cells["I2"].attrib["s"] == "6"
