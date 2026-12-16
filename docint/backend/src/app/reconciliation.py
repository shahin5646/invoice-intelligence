"""Reconciliation check comparing approved documents, outbox, and accounting sink (M8.3)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from psycopg import AsyncConnection

from app.exports import ExportSink


@dataclass(frozen=True)
class ReconciliationReport:
    checked: int
    matched: int
    missing_outbox: list[str]
    unsynced_outbox: list[dict[str, Any]]
    missing_in_sink: list[dict[str, Any]]
    ref_mismatch: list[dict[str, Any]]

    @property
    def ok(self) -> bool:
        return (
            not self.missing_outbox
            and not self.unsynced_outbox
            and not self.missing_in_sink
            and not self.ref_mismatch
        )

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "ok": self.ok}


async def reconcile_tenant_outbox(
    conn: AsyncConnection[Any],
    sink: ExportSink,
) -> ReconciliationReport:
    """Verify every APPROVED document has a matching, verified posting in `sink`."""
    missing_rows = await (
        await conn.execute(
            """SELECT d.id
               FROM documents d
               LEFT JOIN outbox o ON o.document_id = d.id AND o.sink = %s
               WHERE d.status = 'APPROVED' AND o.id IS NULL
               ORDER BY d.created_at ASC""",
            (sink.name,),
        )
    ).fetchall()
    missing_outbox = [str(r["id"]) for r in missing_rows]

    outbox_rows = await (
        await conn.execute(
            """SELECT id, document_id, idempotency_key, status, external_ref, last_error
               FROM outbox
               WHERE sink = %s
               ORDER BY created_at ASC""",
            (sink.name,),
        )
    ).fetchall()

    matched = 0
    unsynced_outbox: list[dict[str, Any]] = []
    missing_in_sink: list[dict[str, Any]] = []
    ref_mismatch: list[dict[str, Any]] = []

    for row in outbox_rows:
        outbox_id = str(row["id"])
        doc_id = str(row["document_id"])
        key = row["idempotency_key"]
        if row["status"] != "sent":
            unsynced_outbox.append(
                {
                    "outbox_id": outbox_id,
                    "document_id": doc_id,
                    "status": row["status"],
                    "last_error": row["last_error"],
                }
            )
            continue

        sink_ref = await sink.exists(key)
        if sink_ref is None:
            missing_in_sink.append(
                {
                    "outbox_id": outbox_id,
                    "document_id": doc_id,
                    "idempotency_key": key,
                    "recorded_ref": row["external_ref"],
                }
            )
        elif row["external_ref"] and sink_ref != row["external_ref"]:
            ref_mismatch.append(
                {
                    "outbox_id": outbox_id,
                    "document_id": doc_id,
                    "idempotency_key": key,
                    "recorded_ref": row["external_ref"],
                    "sink_ref": sink_ref,
                }
            )
        else:
            matched += 1

    return ReconciliationReport(
        checked=len(outbox_rows),
        matched=matched,
        missing_outbox=missing_outbox,
        unsynced_outbox=unsynced_outbox,
        missing_in_sink=missing_in_sink,
        ref_mismatch=ref_mismatch,
    )
