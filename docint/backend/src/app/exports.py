"""ExportSink protocol and spreadsheet-safe CSV/XLSX rendering for approved documents."""

import csv
import io
import zipfile
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol, runtime_checkable
from xml.sax.saxutils import escape

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


@runtime_checkable
class ExportSink(Protocol):
    """Target accounting/ERP sink contract (architecture.md §13.3)."""

    name: str

    async def exists(self, idempotency_key: str) -> str | None: ...
    async def publish(self, payload: dict[str, Any], idempotency_key: str) -> str: ...


def safe_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula prefixes (`=`, `+`, `-`, `@`, tab, CR) on text cells."""
    if value is None:
        return ""
    if isinstance(value, (int, Decimal)):
        return str(value)
    text = str(value)
    if text.startswith(_FORMULA_PREFIXES):
        return f"'{text}"
    return text


def _to_decimal_or_none(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


CSV_COLUMNS = (
    "document_id",
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "supplier_tax_id",
    "buyer_name",
    "currency",
    "subtotal",
    "tax_total",
    "grand_total",
    "jurisdiction",
)


def _tax_total(data: dict[str, Any]) -> Decimal:
    tax_lines = data.get("tax_lines") or []
    return sum((Decimal(str(line.get("amount") or "0")) for line in tax_lines), Decimal("0"))


def _row_cells(row: dict[str, Any]) -> list[Any]:
    data = row.get("data") or {}
    return [
        row["document_id"],
        data.get("invoice_number"),
        data.get("invoice_date"),
        data.get("supplier_name"),
        data.get("supplier_tax_id"),
        data.get("buyer_name"),
        data.get("currency") or row.get("currency"),
        _to_decimal_or_none(data.get("subtotal")),
        _tax_total(data),
        _to_decimal_or_none(data.get("grand_total")),
        row.get("jurisdiction"),
    ]


def render_approved_csv(rows: list[dict[str, Any]]) -> str:
    """Render approved document extractions into a formula-neutralized CSV string."""
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(CSV_COLUMNS)
    for row in rows:
        writer.writerow([safe_csv_cell(cell) for cell in _row_cells(row)])
    return buf.getvalue()


XLSX_HEADERS = (
    "Document ID",
    "Invoice No",
    "Invoice Date",
    "Supplier",
    "Supplier Tax ID",
    "Buyer",
    "Currency",
    "Subtotal",
    "Tax Total",
    "Grand Total",
    "Jurisdiction",
)

XLSX_LINE_ITEM_HEADERS = (
    "Document ID",
    "Invoice No",
    "Supplier",
    "Line #",
    "Description",
    "Qty",
    "Unit Rate",
    "Discount",
    "Amount",
)


def _col_letter(idx: int) -> str:
    return chr(ord("A") + idx)


def _xlsx_cell_xml(ref: str, value: Any, *, style_id: int) -> str:
    if isinstance(value, (int, Decimal)):
        return f'<c r="{ref}" s="{style_id}"><v>{value}</v></c>'
    text = safe_csv_cell(value)
    return f'<c r="{ref}" s="{style_id}" t="inlineStr"><is><t>{escape(text)}</t></is></c>'


def _line_item_rows(rows: list[dict[str, Any]]) -> list[list[Any]]:
    out: list[list[Any]] = []
    for row in rows:
        data = row.get("data") or {}
        inv_no = data.get("invoice_number")
        supplier = data.get("supplier_name")
        for idx, item in enumerate(data.get("line_items") or [], start=1):
            if not isinstance(item, dict):
                continue
            out.append(
                [
                    row["document_id"],
                    inv_no,
                    supplier,
                    idx,
                    item.get("description"),
                    _to_decimal_or_none(item.get("quantity")),
                    _to_decimal_or_none(item.get("rate")),
                    _to_decimal_or_none(item.get("discount")),
                    _to_decimal_or_none(item.get("amount")),
                ]
            )
    return out


def _build_sheet_xml(
    headers: tuple[str, ...],
    data_rows: list[list[Any]],
    *,
    numeric_cols: set[int],
    min_widths: dict[int, int] | None = None,
) -> str:
    all_rows: list[tuple[Any, ...] | list[Any]] = [headers, *data_rows]
    col_count = len(headers)
    widths = [len(h) for h in headers]
    for row in data_rows:
        for c_idx, val in enumerate(row):
            if val is not None:
                s = f"{val:,.2f}" if isinstance(val, Decimal) else str(val)
                widths[c_idx] = max(widths[c_idx], len(s))
    min_w = min_widths or {}
    col_defs = "".join(
        f'<col min="{i + 1}" max="{i + 1}" '
        f'width="{max(min_w.get(i, 12), min(42, widths[i] + 4))}" customWidth="1"/>'
        for i in range(col_count)
    )

    sheet_rows: list[str] = []
    for r_idx, cells in enumerate(all_rows, start=1):
        is_header = r_idx == 1
        ht = "26" if is_header else "21"
        even = (r_idx % 2 == 0) and not is_header
        cell_xml_parts: list[str] = []
        for c_idx, val in enumerate(cells):
            if is_header:
                style_id = 2 if c_idx in numeric_cols else 1
            elif c_idx in numeric_cols:
                style_id = 6 if even else 5
            else:
                style_id = 4 if even else 3
            cell_xml_parts.append(
                _xlsx_cell_xml(f"{_col_letter(c_idx)}{r_idx}", val, style_id=style_id)
            )
        sheet_rows.append(f'<row r="{r_idx}" ht="{ht}" customHeight="1">{"".join(cell_xml_parts)}</row>')

    last_col = _col_letter(col_count - 1)
    last_row = max(1, len(all_rows))
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetViews>"
        '<sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        "</sheetView>"
        "</sheetViews>"
        f"<cols>{col_defs}</cols>"
        f"<sheetData>{''.join(sheet_rows)}</sheetData>"
        f'<autoFilter ref="A1:{last_col}{last_row}"/>'
        "</worksheet>"
    )


def _styles_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="11"/><color rgb="FF0F172A"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>'
        "</fonts>"
        '<fills count="4">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF1E293B"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFF8FAFC"/></patternFill></fill>'
        "</fills>"
        '<borders count="2">'
        "<border><left/><right/><top/><bottom/><diagonal/></border>"
        '<border>'
        '<left style="thin"><color rgb="FFE2E8F0"/></left>'
        '<right style="thin"><color rgb="FFE2E8F0"/></right>'
        '<top style="thin"><color rgb="FFE2E8F0"/></top>'
        '<bottom style="thin"><color rgb="FFE2E8F0"/></bottom>'
        "<diagonal/>"
        "</border>"
        "</borders>"
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="7">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" '
        'applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1">'
        '<alignment horizontal="left" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" '
        'applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1">'
        '<alignment horizontal="right" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" '
        'applyBorder="1" applyAlignment="1">'
        '<alignment horizontal="left" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="3" borderId="1" xfId="0" '
        'applyFill="1" applyBorder="1" applyAlignment="1">'
        '<alignment horizontal="left" vertical="center"/></xf>'
        '<xf numFmtId="4" fontId="0" fillId="0" borderId="1" xfId="0" '
        'applyNumberFormat="1" applyBorder="1" applyAlignment="1">'
        '<alignment horizontal="right" vertical="center"/></xf>'
        '<xf numFmtId="4" fontId="0" fillId="3" borderId="1" xfId="0" '
        'applyNumberFormat="1" applyFill="1" applyBorder="1" applyAlignment="1">'
        '<alignment horizontal="right" vertical="center"/></xf>'
        "</cellXfs>"
        "</styleSheet>"
    )


def render_approved_xlsx(rows: list[dict[str, Any]]) -> bytes:
    """Render approved documents into a styled OOXML .xlsx workbook with numeric cells preserved."""
    approved_xml = _build_sheet_xml(
        XLSX_HEADERS,
        [_row_cells(r) for r in rows],
        numeric_cols={7, 8, 9},
        min_widths={0: 36, 1: 15, 2: 14, 3: 24, 4: 18, 5: 20, 6: 11, 7: 14, 8: 14, 9: 15, 10: 14},
    )
    items_xml = _build_sheet_xml(
        XLSX_LINE_ITEM_HEADERS,
        _line_item_rows(rows),
        numeric_cols={3, 5, 6, 7, 8},
        min_widths={0: 36, 1: 15, 2: 24, 3: 8, 4: 30, 5: 10, 6: 13, 7: 12, 8: 14},
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet2.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        "<sheets>"
        '<sheet name="Approved" sheetId="1" r:id="rId1"/>'
        '<sheet name="Line Items" sheetId="2" r:id="rId2"/>'
        "</sheets>"
        "</workbook>"
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet2.xml"/>'
        '<Relationship Id="rId3" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        "</Relationships>"
    )

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/styles.xml", _styles_xml())
        zf.writestr("xl/worksheets/sheet1.xml", approved_xml)
        zf.writestr("xl/worksheets/sheet2.xml", items_xml)
    return out.getvalue()
