"""Inbound email webhook endpoint (signature, timestamp, SPF/DKIM, allow-list, AV, ingest)."""

import base64
import hashlib
import hmac
import re
import time
import uuid
from pathlib import PurePosixPath
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from app.antivirus import AntivirusScanner
from app.api.deps import get_pool, get_settings, get_storage, tenant_tx
from app.api.routes_admin import effective_tenant_config
from app.audit import write_audit_event
from app.core.config import Settings
from app.storage import ObjectStorage

router = APIRouter(prefix="/inbound", tags=["inbound"])

_RECIPIENT_UUID_RE = re.compile(
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)
_ALLOWED_EXTENSIONS = frozenset({".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"})
MAX_WEBHOOK_SKEW_S = 300


class InboundAttachment(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)
    content_type: str = Field(default="application/octet-stream", max_length=128)
    content_base64: str = Field(..., min_length=1)


class InboundEmailRequest(BaseModel):
    recipient: str = Field(..., min_length=3, max_length=255)
    sender: str = Field(..., min_length=3, max_length=255)
    spf_pass: bool
    dkim_pass: bool
    attachments: list[InboundAttachment] = Field(..., min_length=1, max_length=20)


def sign_webhook(body: bytes, timestamp: int, secret: str) -> str:
    msg = f"{timestamp}.".encode("ascii") + body
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def _verify_webhook(
    raw_body: bytes, signature: str | None, timestamp_raw: str | None, secret: str
) -> None:
    if not secret:
        raise HTTPException(status_code=503, detail="Inbound webhook secret is not configured")
    if not signature or not timestamp_raw:
        raise HTTPException(status_code=401, detail="Missing webhook signature or timestamp")
    try:
        ts = int(timestamp_raw)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="Invalid webhook timestamp") from exc
    if abs(int(time.time()) - ts) > MAX_WEBHOOK_SKEW_S:
        raise HTTPException(status_code=401, detail="Webhook timestamp expired")
    expected = sign_webhook(raw_body, ts, secret)
    if not hmac.compare_digest(signature.lower(), expected.lower()):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")


def _sender_allowed(sender: str, allow_list: list[str]) -> bool:
    if not allow_list:
        return True
    s_norm = sender.strip().lower()
    domain = s_norm.partition("@")[2]
    for entry in allow_list:
        e_norm = entry.strip().lower()
        if e_norm == s_norm or (e_norm.startswith("@") and domain == e_norm[1:]):
            return True
    return False


def _get_antivirus(request: Request) -> AntivirusScanner:
    return request.app.state.antivirus


@router.post("/email")
async def inbound_email(
    request: Request,
    x_webhook_signature: str | None = Header(default=None),
    x_webhook_timestamp: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
    pool=Depends(get_pool),
    storage: ObjectStorage = Depends(get_storage),
    antivirus: AntivirusScanner = Depends(_get_antivirus),
) -> dict[str, Any]:
    raw_body = await request.body()
    _verify_webhook(raw_body, x_webhook_signature, x_webhook_timestamp, settings.inbound_webhook_secret)
    body = InboundEmailRequest.model_validate_json(raw_body)

    if not (body.spf_pass and body.dkim_pass):
        raise HTTPException(status_code=403, detail="SPF/DKIM verification failed")

    match = _RECIPIENT_UUID_RE.search(body.recipient)
    if not match:
        raise HTTPException(status_code=404, detail="Unknown tenant recipient")
    tenant_id = str(uuid.UUID(match.group(1)))

    async with tenant_tx(pool, tenant_id) as conn:
        conn.row_factory = dict_row
        t_row = await (
            await conn.execute("SELECT id, config FROM tenants WHERE id = %s", (tenant_id,))
        ).fetchone()
        if t_row is None:
            raise HTTPException(status_code=404, detail="Tenant not found")
        raw_cfg = t_row["config"] or {}
        allow_list = list(raw_cfg.get("allowed_senders") or [])
        if not _sender_allowed(body.sender, allow_list):
            raise HTTPException(status_code=403, detail="Sender not in tenant allow-list")

        t_cfg = effective_tenant_config(raw_cfg, settings)
        max_bytes = t_cfg.max_file_mb * 1024 * 1024
        max_attachments = int(raw_cfg.get("max_email_attachments", 10))
        if len(body.attachments) > max_attachments:
            raise HTTPException(status_code=413, detail="Too many email attachments")

        results: list[dict[str, Any]] = []
        for att in body.attachments:
            ext = PurePosixPath(att.filename.replace("\\", "/")).suffix.lower()
            if ext not in _ALLOWED_EXTENSIONS:
                raise HTTPException(status_code=415, detail=f"Unsupported attachment type: {ext}")
            try:
                raw_bytes = base64.b64decode(att.content_base64, validate=True)
            except Exception as exc:
                raise HTTPException(status_code=400, detail="Invalid base64 attachment") from exc
            if len(raw_bytes) > max_bytes:
                raise HTTPException(
                    status_code=413,
                    detail=f"Attachment exceeds {t_cfg.max_file_mb} MB limit",
                )

            sha = hashlib.sha256(raw_bytes).digest()
            existing = await (
                await conn.execute("SELECT id, status FROM documents WHERE sha256 = %s", (sha,))
            ).fetchone()
            if existing is not None:
                results.append(
                    {"document_id": str(existing["id"]), "status": existing["status"], "duplicate": True}
                )
                continue

            clean, threat = antivirus.scan(raw_bytes)
            doc_id = uuid.uuid4()
            safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", PurePosixPath(att.filename).name) or "att.bin"
            file_key = f"{tenant_id}/{doc_id}/{safe_name}"
            storage.put_bytes(file_key, raw_bytes, att.content_type)

            if not clean:
                await conn.execute(
                    """INSERT INTO documents
                       (id, tenant_id, sha256, file_key, source, status, failure_reason)
                       VALUES (%s, %s, %s, %s, 'email', 'QUARANTINED', %s)""",
                    (doc_id, tenant_id, sha, file_key, f"antivirus:{threat}"),
                )
                await write_audit_event(
                    conn,
                    tenant_id=tenant_id,
                    actor_type="system",
                    actor_id="antivirus",
                    action="document.quarantined",
                    document_id=str(doc_id),
                    payload={"reason": "antivirus", "threat": threat},
                    dedup_key=f"av-email:{doc_id}",
                )
                results.append(
                    {"document_id": str(doc_id), "status": "QUARANTINED", "duplicate": False}
                )
                continue

            await conn.execute(
                """INSERT INTO documents
                   (id, tenant_id, sha256, file_key, source, status)
                   VALUES (%s, %s, %s, %s, 'email', 'QUEUED')""",
                (doc_id, tenant_id, sha, file_key),
            )
            await conn.execute(
                """INSERT INTO jobs (tenant_id, document_id, run_no, kind, dedup_key)
                   VALUES (%s, %s, 1, 'process', %s)
                   ON CONFLICT (dedup_key) DO NOTHING""",
                (tenant_id, doc_id, f"process:{doc_id}:1"),
            )
            await write_audit_event(
                conn,
                tenant_id=tenant_id,
                actor_type="system",
                actor_id="inbound_email",
                action="document.received",
                document_id=str(doc_id),
                payload={"source": "email", "size_bytes": len(raw_bytes)},
                dedup_key=f"received:{doc_id}:1",
            )
            results.append({"document_id": str(doc_id), "status": "QUEUED", "duplicate": False})

    return {"accepted": len(results), "items": results, "status_code": status.HTTP_200_OK}
