"""Write-once immutable audit log export to object storage (M8.3)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from psycopg import AsyncConnection

from app.storage import ObjectStorage


class AuditExportExistsError(FileExistsError):
    """Raised when attempting to overwrite an existing write-once audit export."""


@dataclass(frozen=True)
class AuditExportResult:
    object_key: str
    manifest_key: str
    sha256: str
    row_count: int


async def export_audit_log_write_once(
    conn: AsyncConnection[Any],
    storage: ObjectStorage,
    *,
    tenant_id: str,
    batch_label: str,
) -> AuditExportResult:
    """Export tenant audit_log rows to an immutable JSONL + SHA-256 manifest in storage."""
    clean_label = batch_label.strip().replace("/", "_")
    if not clean_label:
        raise ValueError("batch_label must not be empty")

    object_key = f"audit-exports/{tenant_id}/{clean_label}.jsonl"
    manifest_key = f"audit-exports/{tenant_id}/{clean_label}.sha256"

    if storage.exists(object_key) or storage.exists(manifest_key):
        raise AuditExportExistsError(
            f"Write-once audit export already exists for key={object_key}"
        )

    rows = await (
        await conn.execute(
            """SELECT id, tenant_id, ts, actor_type, actor_id, action,
                      document_id, payload, dedup_key
               FROM audit_log
               ORDER BY id ASC"""
        )
    ).fetchall()

    lines = []
    for r in rows:
        record = {
            "id": int(r["id"]),
            "tenant_id": str(r["tenant_id"]),
            "ts": r["ts"].isoformat(),
            "actor_type": r["actor_type"],
            "actor_id": r["actor_id"],
            "action": r["action"],
            "document_id": str(r["document_id"]) if r["document_id"] else None,
            "payload": r["payload"],
            "dedup_key": r["dedup_key"],
        }
        lines.append(json.dumps(record, sort_keys=True, separators=(",", ":")))

    body = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
    digest = hashlib.sha256(body).hexdigest()
    manifest = json.dumps(
        {
            "tenant_id": tenant_id,
            "batch_label": clean_label,
            "object_key": object_key,
            "row_count": len(lines),
            "sha256": digest,
        },
        sort_keys=True,
        indent=2,
    ).encode("utf-8")

    storage.put_bytes(object_key, body, content_type="application/x-ndjson")
    storage.put_bytes(manifest_key, manifest, content_type="application/json")

    return AuditExportResult(
        object_key=object_key,
        manifest_key=manifest_key,
        sha256=digest,
        row_count=len(lines),
    )
