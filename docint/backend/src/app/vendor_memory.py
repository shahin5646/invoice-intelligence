"""Correction-driven vendor memory & master profile helpers (architecture.md §9, M9.1)."""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from psycopg import AsyncConnection

from app.audit import write_audit_event

MAX_VENDOR_EXAMPLES = 50
MAX_MEMORY_AGE_DAYS = 180
SPIKE_MIN_DOCS = 5
SPIKE_MAX_CORRECTIONS_PER_DOC = 0.5

_BD_BIN_RE = re.compile(r"\b(\d{9}-?\d{4})\b")
_IN_GSTIN_RE = re.compile(r"\b(\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b")


def normalize_vendor_name(name: str) -> str:
    return " ".join(name.strip().lower().split())


def normalize_tax_id(raw: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", raw.strip().upper())


def find_vendor_tax_ids_in_ocr(
    ocr_text: str, *, tenant_tax_id: str | None = None
) -> list[str]:
    """Extract candidate supplier tax IDs (BD BIN / IN GSTIN) from OCR, dropping tenant's own ID."""
    own = normalize_tax_id(tenant_tax_id) if tenant_tax_id else None
    found: list[str] = []
    seen: set[str] = set()
    for match in (*_IN_GSTIN_RE.findall(ocr_text.upper()), *_BD_BIN_RE.findall(ocr_text)):
        norm = normalize_tax_id(match)
        if not norm or norm == own or norm in seen:
            continue
        seen.add(norm)
        found.append(norm)
    return found


def _filter_valid_corrections(
    items: list[dict[str, Any]],
    *,
    schema_version: str,
    max_age_days: int = MAX_MEMORY_AGE_DAYS,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    cutoff = (now or datetime.now(UTC)) - timedelta(days=max_age_days)
    kept: list[dict[str, Any]] = []
    for item in items:
        if item.get("schema_version") != schema_version:
            continue
        ts_raw = item.get("created_at")
        if ts_raw:
            ts = datetime.fromisoformat(ts_raw)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=UTC)
            if ts < cutoff:
                continue
        kept.append(item)
    return kept[-MAX_VENDOR_EXAMPLES:]


async def fetch_vendor_memory(
    conn: AsyncConnection[Any],
    *,
    ocr_text: str,
    schema_version: str,
    tenant_tax_id: str | None = None,
    memory_enabled: bool = True,
    max_age_days: int = MAX_MEMORY_AGE_DAYS,
    spike_min_docs: int = SPIKE_MIN_DOCS,
    spike_threshold: float = SPIKE_MAX_CORRECTIONS_PER_DOC,
) -> dict[str, Any] | None:
    """Lookup vendor profile & valid correction hints by OCR tax ID (returns None on kill switch)."""
    if not memory_enabled:
        return None
    candidates = find_vendor_tax_ids_in_ocr(ocr_text, tenant_tax_id=tenant_tax_id)
    if not candidates:
        return None

    row = await (
        await conn.execute(
            """SELECT id, tax_id, canonical_name, defaults, corrections, schema_version,
                      memory_enabled, doc_count, correction_count
               FROM vendor_profiles
               WHERE tax_id = ANY(%s)
               LIMIT 1""",
            (candidates,),
        )
    ).fetchone()
    if row is None or not row["memory_enabled"]:
        return None

    doc_count = int(row["doc_count"] or 0)
    corr_count = int(row["correction_count"] or 0)
    if doc_count >= spike_min_docs and (corr_count / max(1, doc_count)) > spike_threshold:
        return None

    if row["schema_version"] != schema_version:
        return None

    alias_rows = await (
        await conn.execute(
            "SELECT alias_name FROM vendor_aliases WHERE vendor_id = %s ORDER BY created_at ASC",
            (row["id"],),
        )
    ).fetchall()

    valid_corrections = _filter_valid_corrections(
        list(row["corrections"] or []),
        schema_version=schema_version,
        max_age_days=max_age_days,
    )
    return {
        "vendor_id": str(row["id"]),
        "tax_id": row["tax_id"],
        "canonical_name": row["canonical_name"],
        "aliases": [r["alias_name"] for r in alias_rows],
        "defaults": row["defaults"] or {},
        "corrections": valid_corrections,
    }


async def load_vendor_master_for_validation(
    conn: AsyncConnection[Any],
    *,
    supplier_tax_id: str | None,
) -> tuple[str | None, str | None, frozenset[str]]:
    """Load vendor master tax ID, canonical name, and aliases for V16 validation."""
    if not supplier_tax_id:
        return None, None, frozenset()
    norm_tax = normalize_tax_id(supplier_tax_id)
    row = await (
        await conn.execute(
            "SELECT id, tax_id, canonical_name FROM vendor_profiles WHERE tax_id = %s",
            (norm_tax,),
        )
    ).fetchone()
    if row is None:
        return None, None, frozenset()
    alias_rows = await (
        await conn.execute(
            "SELECT alias_name FROM vendor_aliases WHERE vendor_id = %s",
            (row["id"],),
        )
    ).fetchall()
    return row["tax_id"], row["canonical_name"], frozenset(r["alias_name"] for r in alias_rows)


async def record_approved_corrections(
    conn: AsyncConnection[Any],
    *,
    tenant_id: str,
    supplier_tax_id: str,
    supplier_name: str,
    corrections: list[dict[str, Any]],
    schema_version: str,
    approved_by: str,
    document_id: str | None = None,
) -> str | None:
    """Persist approved reviewer corrections into vendor_profiles and vendor_aliases (cap 50)."""
    norm_tax = normalize_tax_id(supplier_tax_id)
    clean_name = supplier_name.strip() or norm_tax
    if not norm_tax:
        return None

    now_iso = datetime.now(UTC).isoformat()
    existing = await (
        await conn.execute(
            """SELECT id, canonical_name, corrections, correction_count, doc_count, schema_version
               FROM vendor_profiles
               WHERE tax_id = %s
               FOR UPDATE""",
            (norm_tax,),
        )
    ).fetchone()

    new_hints = [
        {
            "field": c["field_path"],
            "old_value": c.get("old_value"),
            "correct_value": c["new_value"],
            "reason": c["reason_code"],
            "schema_version": schema_version,
            "approved_by": approved_by,
            "created_at": now_iso,
        }
        for c in corrections
    ]

    if existing is None:
        vendor_id = str(uuid.uuid4())
        merged = new_hints[-MAX_VENDOR_EXAMPLES:]
        await conn.execute(
            """INSERT INTO vendor_profiles
               (id, tenant_id, tax_id, canonical_name, corrections, schema_version,
                doc_count, correction_count)
               VALUES (%s, %s, %s, %s, %s::jsonb, %s, 1, %s)""",
            (
                vendor_id,
                tenant_id,
                norm_tax,
                clean_name,
                json.dumps(merged),
                schema_version,
                len(new_hints),
            ),
        )
    else:
        vendor_id = str(existing["id"])
        prev_list = (
            list(existing["corrections"] or [])
            if existing["schema_version"] == schema_version
            else []
        )
        merged = (prev_list + new_hints)[-MAX_VENDOR_EXAMPLES:]
        await conn.execute(
            """UPDATE vendor_profiles
               SET corrections = %s::jsonb,
                   schema_version = %s,
                   doc_count = doc_count + 1,
                   correction_count = correction_count + %s,
                   updated_at = now()
               WHERE id = %s""",
            (json.dumps(merged), schema_version, len(new_hints), vendor_id),
        )

    norm_alias = normalize_vendor_name(clean_name)
    if norm_alias:
        await conn.execute(
            """INSERT INTO vendor_aliases (id, tenant_id, vendor_id, alias_name, normalized_alias)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (tenant_id, normalized_alias) DO NOTHING""",
            (str(uuid.uuid4()), tenant_id, vendor_id, clean_name, norm_alias),
        )

    if new_hints:
        await write_audit_event(
            conn,
            tenant_id=tenant_id,
            actor_type="user",
            actor_id=approved_by,
            action="memory.written",
            document_id=document_id,
            payload={
                "vendor_id": vendor_id,
                "tax_id": norm_tax,
                "hint_count": len(new_hints),
                "schema_version": schema_version,
            },
        )
    return vendor_id


async def check_and_invalidate_on_spike(
    conn: AsyncConnection[Any],
    *,
    tenant_id: str,
    tax_id: str,
    min_docs: int = SPIKE_MIN_DOCS,
    spike_threshold: float = SPIKE_MAX_CORRECTIONS_PER_DOC,
) -> bool:
    """Disable & clear vendor memory when correction rate exceeds `spike_threshold`."""
    norm_tax = normalize_tax_id(tax_id)
    row = await (
        await conn.execute(
            """SELECT id, doc_count, correction_count, memory_enabled
               FROM vendor_profiles
               WHERE tax_id = %s
               FOR UPDATE""",
            (norm_tax,),
        )
    ).fetchone()
    if row is None or not row["memory_enabled"]:
        return False

    doc_count = int(row["doc_count"] or 0)
    corr_count = int(row["correction_count"] or 0)
    rate = corr_count / max(1, doc_count)
    if doc_count < min_docs or rate <= spike_threshold:
        return False

    vendor_id = str(row["id"])
    await conn.execute(
        """UPDATE vendor_profiles
           SET corrections = '[]'::jsonb,
               memory_enabled = false,
               updated_at = now()
           WHERE id = %s""",
        (vendor_id,),
    )
    await write_audit_event(
        conn,
        tenant_id=tenant_id,
        actor_type="system",
        actor_id="memory_guard",
        action="memory.invalidated",
        payload={
            "vendor_id": vendor_id,
            "tax_id": norm_tax,
            "reason": "correction_rate_spike",
            "doc_count": doc_count,
            "correction_count": corr_count,
            "rate": round(rate, 4),
        },
    )
    return True


async def invalidate_vendor_memory(
    conn: AsyncConnection[Any],
    *,
    tenant_id: str,
    tax_id: str | None = None,
    reason: str = "manual_invalidation",
    actor_id: str = "admin",
) -> int:
    """Clear stored corrections for one vendor (by `tax_id`) or all tenant vendors."""
    if tax_id is not None:
        norm_tax = normalize_tax_id(tax_id)
        rows = await (
            await conn.execute(
                """UPDATE vendor_profiles
                   SET corrections = '[]'::jsonb,
                       updated_at = now()
                   WHERE tax_id = %s
                   RETURNING id, tax_id""",
                (norm_tax,),
            )
        ).fetchall()
    else:
        rows = await (
            await conn.execute(
                """UPDATE vendor_profiles
                   SET corrections = '[]'::jsonb,
                       updated_at = now()
                   RETURNING id, tax_id"""
            )
        ).fetchall()

    for r in rows:
        await write_audit_event(
            conn,
            tenant_id=tenant_id,
            actor_type="user" if actor_id != "system" else "system",
            actor_id=actor_id,
            action="memory.invalidated",
            payload={"vendor_id": str(r["id"]), "tax_id": r["tax_id"], "reason": reason},
        )
    return len(rows)
