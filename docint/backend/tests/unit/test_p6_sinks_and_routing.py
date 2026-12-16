"""Unit tests for P6.1 Tally VAT/SD ledgers and ZohoBooksExportSink."""
import xml.etree.ElementTree as ET

import pytest

from app.exports import ExportSink
from app.extraction.egress import RemoteEgressBlockedError
from app.sinks.tally import TallyLedgerConfig, build_voucher_xml
from app.sinks.zoho import ZohoBooksExportSink, build_zoho_bill_payload


def test_tally_bd_vat_and_sd_ledgers_balance():
    payload = {
        "data": {
            "supplier_name": "Dhaka Steel Ltd",
            "invoice_number": "M63-2026-009",
            "invoice_date": "2026-07-15",
            "currency": "BDT",
            "subtotal": "1000.00",
            "tax_lines": [
                {"label": "SD", "rate": "10", "amount": "100.00"},
                {"label": "VAT", "rate": "15", "amount": "165.00"},
            ],
            "grand_total": "1265.00",
        }
    }
    xml_str = build_voucher_xml(payload, "idem-1", ledger_config=TallyLedgerConfig())
    root = ET.fromstring(xml_str)
    entries = root.findall(".//ALLLEDGERENTRIES.LIST")
    assert len(entries) == 4
    ledgers = {
        e.findtext("LEDGERNAME"): e.findtext("AMOUNT")
        for e in entries
    }
    assert ledgers["Dhaka Steel Ltd"] == "1265.00"
    assert ledgers["Purchases"] == "-1000.00"
    assert ledgers["Supplementary Duty (SD)"] == "-100.00"
    assert ledgers["Input VAT 15%"] == "-165.00"


@pytest.mark.anyio
async def test_zoho_books_sink_protocol_and_egress_guard():
    sink = ZohoBooksExportSink(
        base_url="https://books.zoho.com",
        organization_id="org-1",
        access_token="tok",
    )
    assert isinstance(sink, ExportSink)
    bill = build_zoho_bill_payload(
        {
            "data": {
                "invoice_number": "INV-10",
                "supplier_name": "Acme BD",
                "currency": "BDT",
                "grand_total": "500.00",
                "line_items": [
                    {"description": "Paper", "quantity": "2", "rate": "250.00", "amount": "500.00"}
                ],
            }
        },
        "idem-z1",
    )
    assert bill["bill_number"] == "INV-10"
    assert bill["currency_code"] == "BDT"
    assert bill["line_items"][0]["quantity"] == "2"
    assert bill["line_items"][0]["rate"] == "250.00"
    with pytest.raises(RemoteEgressBlockedError):
        await sink.publish({"data": {"grand_total": "500.00"}}, "idem-z1")


@pytest.mark.anyio
async def test_finalize_non_invoice_skips_invoice_keys_and_tally_outbox(tmp_path):
    from contextlib import asynccontextmanager

    from app.graph.services import GraphServices
    from app.storage import LocalStorage

    executed: list[tuple[str, tuple | None]] = []

    class _Res:
        def __init__(self, row):
            self._row = row

        async def fetchone(self):
            return self._row

    class _Conn:
        row_factory = None

        async def execute(self, sql, params=None):
            executed.append((sql, params))
            if "FROM extractions" in sql:
                return _Res({"id": "ext-1", "data": {"risk_findings": [], "clauses": []}})
            return _Res(None)

    class _Pool:
        @asynccontextmanager
        async def connection(self):
            class _Tx:
                async def __aenter__(self):
                    return None

                async def __aexit__(self, *a):
                    return False

            conn = _Conn()
            conn.transaction = lambda: _Tx()
            yield conn

    svc = GraphServices(_Pool(), LocalStorage(tmp_path))
    ok = await svc.finalize(
        {
            "tenant_id": "00000000-0000-0000-0000-000000000001",
            "doc_id": "00000000-0000-0000-0000-000000000002",
            "run_no": 1,
            "doc_type": "contract",
        }
    )
    assert ok is True
    assert not any("INSERT INTO invoice_keys" in sql for sql, _ in executed)
    assert not any("INSERT INTO outbox" in sql for sql, _ in executed)
    update_doc = [(sql, p) for sql, p in executed if "UPDATE documents" in sql]
    assert len(update_doc) == 1
    assert update_doc[0][1][0] is False
