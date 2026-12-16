"""Integration test: killing the outbox publisher mid-send causes 0 lost or double postings (M8.4)."""

import json
import os
import subprocess
import sys
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psycopg
import pytest
from helpers import add_document, add_tenant, admin, run_async, scalar

from app.api.deps import tenant_tx
from app.jobs.publisher import publish_one
from app.reconciliation import reconcile_tenant_outbox
from app.sinks.tally import TallyExportSink

pytestmark = pytest.mark.integration


class _TallyTestServer:
    def __init__(self, marker: Path) -> None:
        self.vouchers: dict[str, dict[str, str]] = {}
        self.create_calls = 0
        self.export_calls = 0
        self.stall_after_commit = True
        self._next_id = 100
        self.marker = marker
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length).decode("utf-8")
                root = ET.fromstring(body)
                req_type = root.findtext(".//TALLYREQUEST")

                if req_type == "Export":
                    parent.export_calls += 1
                    formula = root.findtext('.//SYSTEM[@NAME="DocIntKeyFilter"]') or ""
                    found = None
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
                    parent.create_calls += 1
                    parent._next_id += 1
                    master_id = str(parent._next_id)
                    parent.vouchers[ref] = {
                        "master_id": master_id,
                        "voucher_number": vch_no,
                        "voucher_type": vch.attrib.get("VCHTYPE", "Purchase"),
                    }
                    parent.marker.write_text(master_id, encoding="utf-8")
                    if parent.stall_after_commit:
                        time.sleep(10)
                        return
                    resp = "<RESPONSE><CREATED>1</CREATED><ERRORS>0</ERRORS></RESPONSE>"
                else:
                    resp = "<RESPONSE><ERRORS>1</ERRORS><LINEERROR>Bad request</LINEERROR></RESPONSE>"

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

    def __enter__(self) -> "_TallyTestServer":
        self._thread.start()
        return self

    def __exit__(self, *args) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2)


def test_kill_mid_send_produces_zero_lost_or_double_postings(dsn, tmp_path):
    marker = tmp_path / "tally_committed.flag"

    async def seed() -> tuple[str, str, str, str]:
        a = await admin(dsn)
        t = str(await add_tenant(a))
        d = str(await add_document(a, t))
        await a.execute(
            "UPDATE documents SET status = 'APPROVED', sync_status = 'PENDING' WHERE id = %s",
            (d,),
        )
        ext_id = str(uuid.uuid4())
        payload_data = {
            "supplier_name": "KillTest Supplier",
            "invoice_number": "INV-KILL-1",
            "invoice_date": "2026-12-12",
            "currency": "BDT",
            "grand_total": "500.00",
        }
        await a.execute(
            """INSERT INTO extractions
               (id, tenant_id, document_id, run_no, stage, revision,
                schema_version, prompt_version, model, data, signals, issues)
               VALUES (%s, %s, %s, 1, 'model', 0, 'inv-1.0', 'invoice-v1', 'fake',
                       %s::jsonb, '{}'::jsonb, '[]'::jsonb)""",
            (ext_id, t, d, json.dumps(payload_data)),
        )
        outbox_id = str(uuid.uuid4())
        idem_key = f"{t}:{d}:{ext_id}:tally"
        await a.execute(
            """INSERT INTO outbox
               (id, tenant_id, document_id, extraction_id, sink, idempotency_key, payload)
               VALUES (%s, %s, %s, %s, 'tally', %s, %s::jsonb)""",
            (
                outbox_id,
                t,
                d,
                ext_id,
                idem_key,
                json.dumps({"document_id": d, "data": payload_data}),
            ),
        )
        await a.close()
        return t, d, outbox_id, idem_key

    tenant_id, doc_id, outbox_id, idem_key = run_async(seed())

    with _TallyTestServer(marker) as srv:
        child_code = f"""
import asyncio, sys
import psycopg
from app.jobs.publisher import publish_one
from app.sinks.tally import TallyExportSink

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

async def main():
    conn = await psycopg.AsyncConnection.connect({dsn!r}, autocommit=True)
    await conn.execute("SET ROLE docint_publisher")
    sink = TallyExportSink(url={srv.url!r}, timeout_seconds=30.0)
    await publish_one(conn, {{"tally": sink}}, lease_seconds=1)

asyncio.run(main())
"""
        env = os.environ.copy()
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")
        proc = subprocess.Popen([sys.executable, "-c", child_code], env=env)
        try:
            deadline = time.monotonic() + 15.0
            while not marker.exists() and time.monotonic() < deadline:
                assert proc.poll() is None, f"publisher exited early: {proc.returncode}"
                time.sleep(0.05)
            assert marker.exists(), "publisher never reached Tally import commit"
            proc.kill()
            proc.wait(timeout=5)
        finally:
            if proc.poll() is None:
                proc.kill()

        # Verify state right after kill: outbox still 'sending', Tally already has 1 voucher
        async def check_mid_crash() -> None:
            a = await admin(dsn)
            assert await scalar(a, "SELECT status FROM outbox WHERE id = %s", (outbox_id,)) == "sending"
            assert await scalar(a, "SELECT attempts FROM outbox WHERE id = %s", (outbox_id,)) == 1
            assert (
                await scalar(a, "SELECT sync_status FROM documents WHERE id = %s", (doc_id,))
                == "PENDING"
            )
            await a.close()

        run_async(check_mid_crash())
        assert srv.create_calls == 1

        # Allow lease (1s) to expire and stop stalling future requests
        srv.stall_after_commit = False
        time.sleep(1.2)

        async def recover_and_reconcile() -> None:
            pub2 = await psycopg.AsyncConnection.connect(dsn, autocommit=True)
            try:
                await pub2.execute("SET ROLE docint_publisher")
                sink = TallyExportSink(url=srv.url)
                assert await publish_one(pub2, {"tally": sink}) is True
            finally:
                await pub2.close()

            a = await admin(dsn)
            assert await scalar(a, "SELECT status FROM outbox WHERE id = %s", (outbox_id,)) == "sent"
            assert (
                await scalar(a, "SELECT external_ref FROM outbox WHERE id = %s", (outbox_id,))
                == "101"
            )
            assert (
                await scalar(a, "SELECT sync_status FROM documents WHERE id = %s", (doc_id,))
                == "SYNCED"
            )
            assert (
                await scalar(
                    a,
                    "SELECT count(*) FROM audit_log WHERE document_id = %s AND action = 'outbox.sent'",
                    (doc_id,),
                )
                == 1
            )
            await a.close()

            from psycopg_pool import AsyncConnectionPool

            pool = AsyncConnectionPool(dsn, min_size=1, max_size=2, open=False)
            await pool.open()
            try:
                async with tenant_tx(pool, tenant_id) as conn:
                    report = await reconcile_tenant_outbox(conn, TallyExportSink(url=srv.url))
            finally:
                await pool.close()

            assert report.ok is True
            assert report.matched == 1
            assert report.missing_in_sink == []

        run_async(recover_and_reconcile())
        assert srv.create_calls == 1
