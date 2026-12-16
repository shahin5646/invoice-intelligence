"""Approved-only export endpoints (never imports or calls the graph)."""

import csv
import io
import json
import uuid

from fastapi import APIRouter, Depends, Response

from app.api.auth import TenantContext
from app.api.deps import get_pool, require_role, tenant_tx
from app.exports import render_approved_csv, render_approved_xlsx, safe_csv_cell
from app.sinks.tally import TallyLedgerConfig, build_voucher_xml
from app.sinks.zoho import build_zoho_bill_payload

router = APIRouter(prefix="/exports", tags=["exports"])


async def _load_approved_rows(
    pool, tenant_id: str, batch_id: uuid.UUID | None = None
) -> list[dict]:
    clauses = [
        "d.status = 'APPROVED'",
        "(d.doc_type IS NULL OR d.doc_type = 'invoice')",
    ]
    params: list[str] = []
    if batch_id is not None:
        clauses.append("d.upload_batch_id = %s")
        params.append(str(batch_id))
    where_sql = " AND ".join(clauses)
    async with tenant_tx(pool, tenant_id) as conn:
        rows = await (
            await conn.execute(
                f"""SELECT d.id AS document_id, d.jurisdiction, d.currency, e.data
                    FROM documents d
                    LEFT JOIN LATERAL (
                        SELECT data
                        FROM extractions
                        WHERE document_id = d.id AND run_no = d.current_run
                        ORDER BY CASE stage WHEN 'reviewed' THEN 3 WHEN 'escalated' THEN 2 ELSE 1 END DESC,
                                 revision DESC
                        LIMIT 1
                    ) e ON true
                    WHERE {where_sql}
                    ORDER BY d.created_at ASC, d.id ASC""",
                tuple(params),
            )
        ).fetchall()
    return [
        {
            "document_id": str(r["document_id"]),
            "jurisdiction": r["jurisdiction"],
            "currency": r["currency"],
            "data": r["data"] or {},
        }
        for r in rows
    ]


@router.get("/csv")
async def export_approved_csv(
    batch_id: uuid.UUID | None = None,
    ctx: TenantContext = Depends(require_role("uploader")),
    pool=Depends(get_pool),
) -> Response:
    """Export only `APPROVED` documents as CSV for the authenticated tenant."""
    rows = await _load_approved_rows(pool, ctx.tenant_id, batch_id=batch_id)
    return Response(
        content=render_approved_csv(rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="approved_invoices.csv"'},
    )


@router.get("/xlsx")
async def export_approved_xlsx(
    batch_id: uuid.UUID | None = None,
    ctx: TenantContext = Depends(require_role("uploader")),
    pool=Depends(get_pool),
) -> Response:
    """Export only `APPROVED` documents as Excel (.xlsx) for the authenticated tenant."""
    rows = await _load_approved_rows(pool, ctx.tenant_id, batch_id=batch_id)
    return Response(
        content=render_approved_xlsx(rows),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="approved_invoices.xlsx"'},
    )


@router.get("/tally.xml")
async def export_approved_tally_xml(
    ctx: TenantContext = Depends(require_role("uploader")),
    pool=Depends(get_pool),
) -> Response:
    """Export only `APPROVED` documents as TallyPrime XML vouchers with BD-VAT/SD ledgers."""
    rows = await _load_approved_rows(pool, ctx.tenant_id)
    cfg = TallyLedgerConfig()
    vouchers = [
        build_voucher_xml(r, f"{ctx.tenant_id}:{r['document_id']}:tally", ledger_config=cfg)
        for r in rows
    ]
    body = (
        "<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>"
        "<BODY><IMPORTDATA><REQUESTDATA>"
    )
    for v in vouchers:
        # Extract <TALLYMESSAGE>...</TALLYMESSAGE> from each voucher envelope
        start = v.find("<TALLYMESSAGE")
        end = v.find("</TALLYMESSAGE>") + len("</TALLYMESSAGE>")
        if start != -1 and end > start:
            body += v[start:end]
    body += "</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>"
    return Response(
        content=body,
        media_type="application/xml; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="approved_tally_vouchers.xml"'},
    )


@router.get("/zoho.json")
async def export_approved_zoho_json(
    ctx: TenantContext = Depends(require_role("uploader")),
    pool=Depends(get_pool),
) -> Response:
    """Export only `APPROVED` documents as Zoho Books Bill JSON payloads."""
    rows = await _load_approved_rows(pool, ctx.tenant_id)
    bills = [
        build_zoho_bill_payload(r, f"{ctx.tenant_id}:{r['document_id']}:zoho")
        for r in rows
    ]
    return Response(
        content=json.dumps({"bills": bills}, indent=2),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="approved_zoho_bills.json"'},
    )


@router.get("/bank-statements.csv")
async def export_approved_bank_statements_csv(
    ctx: TenantContext = Depends(require_role("uploader")),
    pool=Depends(get_pool),
) -> Response:
    """Export approved bank statement transactions as formula-neutralized CSV (P6.2)."""
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        rows = await (
            await conn.execute(
                """SELECT d.id AS document_id, e.data
                   FROM documents d
                   LEFT JOIN LATERAL (
                       SELECT data
                       FROM extractions
                       WHERE document_id = d.id AND run_no = d.current_run
                       ORDER BY CASE stage WHEN 'reviewed' THEN 3 WHEN 'escalated' THEN 2 ELSE 1 END DESC,
                                revision DESC
                       LIMIT 1
                   ) e ON true
                   WHERE d.status = 'APPROVED' AND d.doc_type = 'bank_statement'
                   ORDER BY d.created_at ASC, d.id ASC"""
            )
        ).fetchall()

    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(
        ["document_id", "account_number", "currency", "tx_date", "narration", "debit", "credit", "balance"]
    )
    for r in rows:
        data = r["data"] or {}
        for tx in data.get("transactions") or []:
            writer.writerow(
                [
                    safe_csv_cell(str(r["document_id"])),
                    safe_csv_cell(data.get("account_number")),
                    safe_csv_cell(data.get("currency") or "BDT"),
                    safe_csv_cell(tx.get("tx_date")),
                    safe_csv_cell(tx.get("narration")),
                    safe_csv_cell(tx.get("debit")),
                    safe_csv_cell(tx.get("credit")),
                    safe_csv_cell(tx.get("balance")),
                ]
            )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="approved_bank_statements.csv"'},
    )
