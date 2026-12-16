"""Unit tests for the TallyPrime ExportSink adapter against a local Tally XML HTTP server."""

import asyncio
import threading
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.exports import ExportSink
from app.sinks.tally import TallyExportSink, TallySinkError, TallySinkVerificationError


class _FakeTallyServer:
    def __init__(self, *, drop_readback: bool = False) -> None:
        self.vouchers: dict[str, dict[str, str]] = {}
        self.create_calls = 0
        self.drop_readback = drop_readback
        self._next_id = 100
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length).decode("utf-8")
                root = ET.fromstring(body)
                req_type = root.findtext(".//TALLYREQUEST")

                if req_type == "Export":
                    formula = root.findtext('.//SYSTEM[@NAME="DocIntKeyFilter"]') or ""
                    found = None
                    if not parent.drop_readback:
                        for key, vch in parent.vouchers.items():
                            if f'"{key}"' in formula:
                                found = vch
                                break
                    if found:
                        resp = (
                            "<ENVELOPE><BODY><DATA><COLLECTION><VOUCHER>"
                            f"<MASTERID>{found['master_id']}</MASTERID>"
                            f"<VOUCHERNUMBER>{found['voucher_number']}</VOUCHERNUMBER>"
                            f"<VOUCHERTYPENAME>{found['voucher_type']}</VOUCHERTYPENAME>"
                            "</VOUCHER></COLLECTION></DATA></BODY></ENVELOPE>"
                        )
                    else:
                        resp = "<ENVELOPE><BODY><DATA><COLLECTION /></DATA></BODY></ENVELOPE>"
                elif req_type == "Import Data":
                    vch = root.find(".//VOUCHER")
                    assert vch is not None
                    ref = vch.findtext("REFERENCE") or ""
                    vch_no = vch.findtext("VOUCHERNUMBER") or ""
                    vch_type = vch.attrib.get("VCHTYPE", "Purchase")
                    parent.create_calls += 1
                    parent._next_id += 1
                    master_id = str(parent._next_id)
                    parent.vouchers[ref] = {
                        "master_id": master_id,
                        "voucher_number": vch_no,
                        "voucher_type": vch_type,
                    }
                    resp = "<RESPONSE><CREATED>1</CREATED><ERRORS>0</ERRORS></RESPONSE>"
                else:
                    resp = "<RESPONSE><ERRORS>1</ERRORS><LINEERROR>Unknown request</LINEERROR></RESPONSE>"

                data = resp.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/xml; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def __enter__(self) -> "_FakeTallyServer":
        self._thread.start()
        return self

    def __exit__(self, *args) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2)


SAMPLE_PAYLOAD = {
    "document_id": "doc-1",
    "data": {
        "supplier_name": "Shwapno Super Shop",
        "invoice_number": "INV-2026-001",
        "invoice_date": "2026-12-12",
        "currency": "BDT",
        "grand_total": "1150.00",
    },
}


def test_tally_sink_implements_export_sink_protocol():
    sink = TallyExportSink()
    assert isinstance(sink, ExportSink)
    assert sink.name == "tally"


def test_tally_sink_publish_exists_readback_and_reverse():
    async def run() -> None:
        with _FakeTallyServer() as srv:
            sink = TallyExportSink(url=srv.url, company="DocInt BD Ltd")
            key = "t1:doc-1:ext-1:tally"

            assert await sink.exists(key) is None

            ext_id = await sink.publish(SAMPLE_PAYLOAD, key)
            assert ext_id == "101"
            assert srv.create_calls == 1

            # Second publish is idempotent via exists(key)
            ext_id_again = await sink.publish(SAMPLE_PAYLOAD, key)
            assert ext_id_again == "101"
            assert srv.create_calls == 1

            # Reversal creates compensating Debit Note idempotently
            rev_id = await sink.reverse(SAMPLE_PAYLOAD, key, reason="Duplicate invoice")
            assert rev_id == "102"
            assert srv.vouchers[f"rev:{key}"]["voucher_type"] == "Debit Note"
            assert srv.create_calls == 2

            rev_id_again = await sink.reverse(SAMPLE_PAYLOAD, key, reason="Duplicate invoice")
            assert rev_id_again == "102"
            assert srv.create_calls == 2

    asyncio.run(run())


def test_tally_sink_readback_failure_raises_verification_error():
    async def run() -> None:
        with _FakeTallyServer(drop_readback=True) as srv:
            sink = TallyExportSink(url=srv.url)
            with pytest.raises(TallySinkVerificationError):
                await sink.publish(SAMPLE_PAYLOAD, "t1:doc-2:ext-2:tally")

    asyncio.run(run())


def test_tally_sink_unreachable_raises_sink_error():
    async def run() -> None:
        sink = TallyExportSink(url="http://127.0.0.1:1", timeout_seconds=0.5)
        with pytest.raises(TallySinkError):
            await sink.exists("t1:doc-3:ext-3:tally")

    asyncio.run(run())
