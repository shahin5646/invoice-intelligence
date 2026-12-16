"""Insert-only audit log writers (architecture.md §14.4)."""

import json
from typing import Any

from psycopg import AsyncConnection

AUDIT_ACTIONS = frozenset(
    {
        "document.received",
        "extraction.created",
        "review.opened",
        "correction.applied",
        "rule.overridden",
        "document.approved",
        "document.rejected",
        "document.quarantined",
        "document.reclassified",
        "document.retried",
        "document.reprocessed",
        "outbox.sent",
        "outbox.skipped_demo",
        "outbox.failed",
        "config.changed",
        "memory.written",
        "memory.invalidated",
        "egress.real_data_sent",
        "egress.released",
    }
)

ACTOR_TYPES = frozenset({"user", "system", "model"})
MODEL_PAYLOAD_KEYS = frozenset({"model", "prompt_version", "schema_version"})


async def write_audit_event(
    conn: AsyncConnection[Any],
    *,
    tenant_id: str,
    actor_type: str,
    actor_id: str | None,
    action: str,
    document_id: str | None = None,
    payload: dict[str, Any] | None = None,
    dedup_key: str | None = None,
) -> None:
    """Append one immutable audit event inside an active tenant transaction."""
    if actor_type not in ACTOR_TYPES:
        raise ValueError(f"Unsupported actor_type: {actor_type}")
    if action not in AUDIT_ACTIONS:
        raise ValueError(f"Unsupported audit action: {action}")
    body = payload or {}
    if actor_type == "model" and not MODEL_PAYLOAD_KEYS.issubset(body):
        missing = sorted(MODEL_PAYLOAD_KEYS - set(body))
        raise ValueError(f"Model audit event missing required payload keys: {missing}")

    if dedup_key is not None:
        await conn.execute(
            """INSERT INTO audit_log
               (tenant_id, actor_type, actor_id, action, document_id, payload, dedup_key)
               VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s)
               ON CONFLICT (dedup_key) DO NOTHING""",
            (tenant_id, actor_type, actor_id, action, document_id, json.dumps(body), dedup_key),
        )
    else:
        await conn.execute(
            """INSERT INTO audit_log
               (tenant_id, actor_type, actor_id, action, document_id, payload)
               VALUES (%s, %s, %s, %s, %s, %s::jsonb)""",
            (tenant_id, actor_type, actor_id, action, document_id, json.dumps(body)),
        )
