"""Upload and document registration endpoints (never imports or calls the graph)."""

import asyncio
import hashlib
import json
import re
import uuid
from pathlib import PurePosixPath
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi import Path as ApiPath
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field, field_validator

from app.antivirus import EICAR_SIGNATURE, ClamdAntivirusScanner
from app.api.auth import TenantContext
from app.api.batch_helpers import assess_batch_row
from app.api.deps import (
    get_pool,
    get_settings,
    get_storage,
    require_role,
    tenant_tx,
)
from app.api.rate_limit import check_global_daily_caps, check_rate_limit, client_rate_key
from app.api.routes_admin import effective_tenant_config
from app.audit import write_audit_event
from app.bank_statements import is_pdf_password_protected, unlock_pdf_bytes
from app.core.config import Settings
from app.observability import send_alert_webhook
from app.storage import ObjectStorage

router = APIRouter(prefix="/documents", tags=["documents"])
batch_router = APIRouter(prefix="/batches", tags=["batches"])

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class RegisterDocumentRequest(BaseModel):
    sha256: str = Field(..., description="64-char hex SHA-256 of the file")
    size_bytes: int = Field(..., gt=0)
    filename: str = Field(..., min_length=1, max_length=255)
    content_type: str = Field(default="application/octet-stream", min_length=1, max_length=128)
    upload_batch_id: uuid.UUID | None = None

    @field_validator("sha256")
    @classmethod
    def _validate_sha256(cls, v: str) -> str:
        if not _SHA256_RE.match(v):
            raise ValueError("sha256 must be 64 hexadecimal characters")
        return v.lower()


class RegisterDocumentResponse(BaseModel):
    document_id: str
    status: str
    duplicate: bool
    file_key: str
    upload_url: str | None = None


class CompleteDocumentResponse(BaseModel):
    document_id: str
    status: str


class PasswordRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=256)


class DocumentDetailResponse(BaseModel):
    document_id: str
    status: str
    doc_type: str | None = None
    jurisdiction: str | None = None
    currency: str | None = None
    current_run: int
    failure_reason: str | None = None
    review_task_id: str | None = None
    review_task_claimed_by_other: bool = False
    extraction: dict[str, Any] | None = None
    issues: list[dict[str, Any]] = Field(default_factory=list)
    audit_summary: list[dict[str, Any]] = Field(default_factory=list)


class PageUrlResponse(BaseModel):
    document_id: str
    page: int
    url: str
    expires_in: int


class ReclassifyRequest(BaseModel):
    doc_type: Literal["invoice", "bank_statement", "contract", "other"]


class ReclassifyResponse(BaseModel):
    document_id: str
    doc_type: str
    current_run: int
    status: str


_MAX_FILENAME_LEN = 128


def _safe_filename(raw: str) -> str:
    name = PurePosixPath(raw.replace("\\", "/")).name.strip()
    if name in ("", ".", ".."):
        return "document.bin"
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    if cleaned in ("", ".", ".."):
        return "document.bin"
    if len(cleaned) > _MAX_FILENAME_LEN:
        suffix = PurePosixPath(cleaned).suffix
        if suffix and len(suffix) < _MAX_FILENAME_LEN:
            stem = cleaned[: _MAX_FILENAME_LEN - len(suffix)]
            cleaned = f"{stem}{suffix}"
        else:
            cleaned = cleaned[:_MAX_FILENAME_LEN]
    return cleaned


@router.post("", response_model=RegisterDocumentResponse)
async def register_document(
    body: RegisterDocumentRequest,
    response: Response,
    request: Request,
    ctx: TenantContext = Depends(require_role("uploader")),
    settings: Settings = Depends(get_settings),
    pool=Depends(get_pool),
    storage: ObjectStorage = Depends(get_storage),
) -> RegisterDocumentResponse:
    check_rate_limit(
        client_rate_key(request, ctx.user_id),
        max_per_minute=settings.rate_limit_per_minute,
    )
    sha_bytes = bytes.fromhex(body.sha256)
    doc_id = uuid.uuid4()
    safe_name = _safe_filename(body.filename)
    file_key = f"{ctx.tenant_id}/{doc_id}/{safe_name}"
    batch_id_str = str(body.upload_batch_id) if body.upload_batch_id else None

    try:
        async with tenant_tx(pool, ctx.tenant_id) as conn:
            t_row = await (
                await conn.execute("SELECT config FROM tenants WHERE id = %s", (ctx.tenant_id,))
            ).fetchone()
            t_cfg = effective_tenant_config(t_row["config"] if t_row else None, settings)
            max_bytes = t_cfg.max_file_mb * 1024 * 1024
            if body.size_bytes > max_bytes:
                raise HTTPException(
                    status_code=413, detail=f"File exceeds {t_cfg.max_file_mb} MB limit"
                )

            existing = await (
                await conn.execute(
                    "SELECT id, status, file_key FROM documents WHERE sha256 = %s",
                    (sha_bytes,),
                )
            ).fetchone()
            if existing is not None:
                response.status_code = status.HTTP_200_OK
                return RegisterDocumentResponse(
                    document_id=str(existing["id"]),
                    status=existing["status"],
                    duplicate=True,
                    file_key=existing["file_key"],
                    upload_url=None,
                )

            if t_cfg.max_daily_documents is not None:
                daily_row = await (
                    await conn.execute(
                        "SELECT count(*) AS cnt FROM documents WHERE created_at >= date_trunc('day', now())"
                    )
                ).fetchone()
                if daily_row and daily_row["cnt"] >= t_cfg.max_daily_documents:
                    raise HTTPException(status_code=429, detail="Daily document limit reached")

            await check_global_daily_caps(
                conn,
                global_daily_doc_cap=settings.global_daily_doc_cap,
                daily_llm_spend_cap_usd=settings.daily_llm_spend_cap_usd,
            )

            if batch_id_str is not None:
                batch_row = await (
                    await conn.execute(
                        "SELECT count(*) AS cnt FROM documents WHERE upload_batch_id = %s",
                        (batch_id_str,),
                    )
                ).fetchone()
                if batch_row and int(batch_row["cnt"]) >= settings.max_files_per_batch:
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            f"Batch limit exceeded: maximum {settings.max_files_per_batch} "
                            "files per batch"
                        ),
                    )

            await conn.execute(
                """INSERT INTO documents
                   (id, tenant_id, sha256, file_key, source, uploaded_by, status, upload_batch_id, filename)
                   VALUES (%s, %s, %s, %s, 'upload', %s, 'AWAITING_UPLOAD', %s, %s)""",
                (doc_id, ctx.tenant_id, sha_bytes, file_key, ctx.user_id, batch_id_str, safe_name),
            )
    except UniqueViolation:
        async with tenant_tx(pool, ctx.tenant_id) as conn:
            existing = await (
                await conn.execute(
                    "SELECT id, status, file_key FROM documents WHERE sha256 = %s",
                    (sha_bytes,),
                )
            ).fetchone()
            if existing is None:
                raise
            response.status_code = status.HTTP_200_OK
            return RegisterDocumentResponse(
                document_id=str(existing["id"]),
                status=existing["status"],
                duplicate=True,
                file_key=existing["file_key"],
                upload_url=None,
            )

    upload_url = storage.presign_put(
        file_key, content_type=body.content_type, content_length=body.size_bytes
    )
    response.status_code = status.HTTP_201_CREATED
    return RegisterDocumentResponse(
        document_id=str(doc_id),
        status="AWAITING_UPLOAD",
        duplicate=False,
        file_key=file_key,
        upload_url=upload_url,
    )


def _stream_sha256_and_size(
    storage: ObjectStorage, key: str, max_bytes: int
) -> tuple[bytes, int, bool]:
    """Stream object in chunks so large uploads never load whole into memory."""
    digest = hashlib.sha256()
    total = 0
    for chunk in storage.iter_chunks(key):
        total += len(chunk)
        if total > max_bytes:
            return b"", total, True
        digest.update(chunk)
    return digest.digest(), total, False


def _stream_scan_antivirus(storage: ObjectStorage, key: str, settings: Settings) -> str | None:
    if getattr(settings, "antivirus_mode", "basic") == "clamd":
        scanner = ClamdAntivirusScanner(
            host=getattr(settings, "clamd_host", "clamd"),
            port=int(getattr(settings, "clamd_port", 3310)),
        )
        clean, sig = scanner.scan_chunks(storage.iter_chunks(key))
        return None if clean else (sig or "ClamAV-Detected")
    return _stream_scan_eicar(storage, key)


def _stream_scan_eicar(storage: ObjectStorage, key: str) -> str | None:
    """Stream-scan for EICAR test signature without loading the entire object."""
    tail = b""
    sig_len = len(EICAR_SIGNATURE)
    for chunk in storage.iter_chunks(key):
        window = tail + chunk
        if EICAR_SIGNATURE in window:
            return "Eicar-Test-Signature"
        tail = window[-(sig_len - 1) :] if sig_len > 1 else b""
    return None


@router.post("/{document_id}/complete", response_model=CompleteDocumentResponse)
async def complete_upload(
    document_id: uuid.UUID,
    ctx: TenantContext = Depends(require_role("uploader")),
    settings: Settings = Depends(get_settings),
    pool=Depends(get_pool),
    storage: ObjectStorage = Depends(get_storage),
) -> CompleteDocumentResponse:
    doc_id = str(document_id)
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        t_row = await (
            await conn.execute("SELECT config FROM tenants WHERE id = %s", (ctx.tenant_id,))
        ).fetchone()
        t_cfg = effective_tenant_config(t_row["config"] if t_row else None, settings)
        doc = await (
            await conn.execute(
                """SELECT id, sha256, file_key, status, current_run
                   FROM documents WHERE id = %s""",
                (doc_id,),
            )
        ).fetchone()
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if doc["status"] == "QUEUED":
        return CompleteDocumentResponse(document_id=doc_id, status="QUEUED")
    if doc["status"] != "AWAITING_UPLOAD":
        raise HTTPException(status_code=409, detail=f"Document is {doc['status']}")

    max_bytes = t_cfg.max_file_mb * 1024 * 1024
    try:
        actual_sha, size_bytes, too_large = await asyncio.to_thread(
            _stream_sha256_and_size, storage, doc["file_key"], max_bytes
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail="Uploaded object not found") from exc

    mismatch_reason = None
    if too_large:
        mismatch_reason = "file_too_large"
    elif actual_sha != bytes(doc["sha256"]):
        mismatch_reason = "sha256_mismatch"
    else:
        threat = await asyncio.to_thread(_stream_scan_antivirus, storage, doc["file_key"], settings)
        if threat is not None:
            mismatch_reason = f"antivirus:{threat}"

    if mismatch_reason is not None:
        async with tenant_tx(pool, ctx.tenant_id) as conn:
            await conn.execute(
                "UPDATE documents SET status = 'QUARANTINED', failure_reason = %s WHERE id = %s",
                (mismatch_reason, doc_id),
            )
            await write_audit_event(
                conn,
                tenant_id=ctx.tenant_id,
                actor_type="system",
                actor_id="api",
                action="document.quarantined",
                document_id=doc_id,
                payload={"reason": mismatch_reason, "size_bytes": size_bytes},
                dedup_key=f"upload-failed:{doc_id}:{doc['current_run']}",
            )
        if settings.alert_webhook_url:
            await asyncio.to_thread(
                send_alert_webhook,
                settings.alert_webhook_url,
                {
                    "tenant_id": ctx.tenant_id,
                    "doc_id": doc_id,
                    "status": "QUARANTINED",
                    "error_class": mismatch_reason,
                },
                allowed_hosts=settings.alert_allowed_hosts,
            )
        raise HTTPException(status_code=422, detail=mismatch_reason)

    if doc["file_key"].lower().endswith(".pdf"):
        try:
            raw_pdf = storage.get_bytes(doc["file_key"])
            if is_pdf_password_protected(raw_pdf):
                async with tenant_tx(pool, ctx.tenant_id) as conn:
                    await conn.execute(
                        """UPDATE documents
                           SET status = 'NEEDS_REVIEW', failure_reason = 'PASSWORD_REQUIRED'
                           WHERE id = %s""",
                        (doc_id,),
                    )
                return CompleteDocumentResponse(document_id=doc_id, status="PASSWORD_REQUIRED")
        except Exception:
            pass

    async with tenant_tx(pool, ctx.tenant_id) as conn:
        await conn.execute(
            "UPDATE documents SET status = 'QUEUED' WHERE id = %s",
            (doc_id,),
        )
        await conn.execute(
            """INSERT INTO jobs (tenant_id, document_id, run_no, kind, dedup_key)
               VALUES (%s, %s, %s, 'process', %s)
               ON CONFLICT (dedup_key) DO NOTHING""",
            (ctx.tenant_id, doc_id, doc["current_run"], f"process:{doc_id}:{doc['current_run']}"),
        )
        await write_audit_event(
            conn,
            tenant_id=ctx.tenant_id,
            actor_type="user",
            actor_id=ctx.user_id,
            action="document.received",
            document_id=doc_id,
            payload={"source": "upload", "size_bytes": size_bytes},
            dedup_key=f"received:{doc_id}:{doc['current_run']}",
        )

    return CompleteDocumentResponse(document_id=doc_id, status="QUEUED")


@router.post("/{document_id}/password", response_model=CompleteDocumentResponse)
async def submit_document_password(
    document_id: uuid.UUID,
    body: PasswordRequest,
    ctx: TenantContext = Depends(require_role("uploader")),
    pool=Depends(get_pool),
    storage=Depends(get_storage),
) -> CompleteDocumentResponse:
    doc_id = str(document_id)
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        doc = await (
            await conn.execute(
                "SELECT id, file_key, status, current_run, failure_reason FROM documents WHERE id = %s",
                (doc_id,),
            )
        ).fetchone()
        if doc is None:
            raise HTTPException(status_code=404, detail="Document not found")
        if doc["failure_reason"] != "PASSWORD_REQUIRED":
            raise HTTPException(status_code=409, detail="Document does not require a password")

    raw_bytes = storage.get_bytes(doc["file_key"])
    try:
        unlocked = unlock_pdf_bytes(raw_bytes, body.password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    storage.put_bytes(doc["file_key"], unlocked, content_type="application/pdf")

    async with tenant_tx(pool, ctx.tenant_id) as conn:
        await conn.execute(
            "UPDATE documents SET status = 'QUEUED', failure_reason = NULL WHERE id = %s",
            (doc_id,),
        )
        await conn.execute(
            """INSERT INTO jobs (tenant_id, document_id, run_no, kind, dedup_key)
               VALUES (%s, %s, %s, 'process', %s)
               ON CONFLICT (dedup_key) DO NOTHING""",
            (ctx.tenant_id, doc_id, doc["current_run"], f"process:{doc_id}:{doc['current_run']}"),
        )
        await write_audit_event(
            conn,
            tenant_id=ctx.tenant_id,
            actor_type="user",
            actor_id=ctx.user_id,
            action="document.received",
            document_id=doc_id,
            payload={"source": "upload", "unlocked": True},
            dedup_key=f"received:{doc_id}:{doc['current_run']}",
        )
    return CompleteDocumentResponse(document_id=doc_id, status="QUEUED")


@router.get("/{document_id}", response_model=DocumentDetailResponse)
async def get_document(
    document_id: uuid.UUID,
    ctx: TenantContext = Depends(require_role("uploader")),
    pool=Depends(get_pool),
) -> DocumentDetailResponse:
    doc_id = str(document_id)
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        doc = await (
            await conn.execute(
                """SELECT id, status, doc_type, jurisdiction, currency, current_run, failure_reason
                   FROM documents WHERE id = %s""",
                (doc_id,),
            )
        ).fetchone()
        if doc is None:
            raise HTTPException(status_code=404, detail="Document not found")

        ext = await (
            await conn.execute(
                """SELECT id, stage, revision, schema_version, prompt_version, model, data, signals, issues
                   FROM extractions
                   WHERE document_id = %s AND run_no = %s
                   ORDER BY created_at DESC LIMIT 1""",
                (doc_id, doc["current_run"]),
            )
        ).fetchone()

        audit_rows = await (
            await conn.execute(
                """SELECT actor_type, actor_id, action, ts, payload
                   FROM audit_log
                   WHERE document_id = %s
                   ORDER BY id DESC LIMIT 20""",
                (doc_id,),
            )
        ).fetchall()

        review_task_id: str | None = None
        review_task_claimed_by_other = False
        if doc["status"] == "NEEDS_REVIEW":
            rt_row = await (
                await conn.execute(
                    """SELECT id, status, assigned_to FROM review_tasks
                       WHERE document_id = %s AND run_no = %s AND status IN ('open', 'claimed')
                       ORDER BY round DESC LIMIT 1""",
                    (doc_id, doc["current_run"]),
                )
            ).fetchone()
            if rt_row is not None:
                review_task_id = str(rt_row["id"])
                review_task_claimed_by_other = bool(
                    rt_row["status"] == "claimed"
                    and rt_row["assigned_to"] is not None
                    and str(rt_row["assigned_to"]) != ctx.user_id
                )

    extraction_payload = None
    issues: list[dict[str, Any]] = []
    if ext is not None:
        extraction_payload = {
            "id": str(ext["id"]),
            "stage": ext["stage"],
            "revision": ext["revision"],
            "schema_version": ext["schema_version"],
            "prompt_version": ext["prompt_version"],
            "model": ext["model"],
            "data": ext["data"],
            "signals": ext["signals"],
        }
        issues = list(ext["issues"] or [])

    audit_summary = [
        {
            "actor_type": r["actor_type"],
            "actor_id": r["actor_id"],
            "action": r["action"],
            "ts": r["ts"].isoformat(),
            "payload": r["payload"],
        }
        for r in audit_rows
    ]
    return DocumentDetailResponse(
        document_id=doc_id,
        status=doc["status"],
        doc_type=doc["doc_type"],
        jurisdiction=doc["jurisdiction"],
        currency=doc["currency"],
        current_run=doc["current_run"],
        failure_reason=doc["failure_reason"],
        review_task_id=review_task_id,
        review_task_claimed_by_other=review_task_claimed_by_other,
        extraction=extraction_payload,
        issues=issues,
        audit_summary=audit_summary,
    )


@router.get("/{document_id}/pages/{page_no}", response_model=PageUrlResponse)
async def get_document_page_url(
    document_id: uuid.UUID,
    page_no: int = ApiPath(..., ge=1, le=200),
    ctx: TenantContext = Depends(require_role("uploader")),
    pool=Depends(get_pool),
    storage: ObjectStorage = Depends(get_storage),
) -> PageUrlResponse:
    doc_id = str(document_id)
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        doc = await (
            await conn.execute("SELECT id FROM documents WHERE id = %s", (doc_id,))
        ).fetchone()
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")

    expires_s = 300
    page_key = f"{ctx.tenant_id}/{doc_id}/pages/p{page_no}.png"
    url = storage.presign_get(page_key, expires_s=expires_s)
    return PageUrlResponse(document_id=doc_id, page=page_no, url=url, expires_in=expires_s)


@router.post("/{document_id}/reclassify", response_model=ReclassifyResponse)
async def reclassify_document(
    document_id: uuid.UUID,
    body: ReclassifyRequest,
    ctx: TenantContext = Depends(require_role("reviewer")),
    pool=Depends(get_pool),
) -> ReclassifyResponse:
    doc_id = str(document_id)
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        doc = await (
            await conn.execute(
                "SELECT id, status, doc_type, current_run FROM documents WHERE id = %s FOR UPDATE",
                (doc_id,),
            )
        ).fetchone()
        if doc is None:
            raise HTTPException(status_code=404, detail="Document not found")
        if doc["status"] != "NEEDS_REVIEW":
            raise HTTPException(
                status_code=409,
                detail="Reclassify is only allowed while document is NEEDS_REVIEW",
            )

        new_run = doc["current_run"] + 1
        await conn.execute(
            """UPDATE review_tasks
               SET status = 'resolved', resolved_by = %s, resolved_at = now()
               WHERE document_id = %s AND status IN ('open', 'claimed')""",
            (ctx.user_id, doc_id),
        )
        await conn.execute(
            """UPDATE documents
               SET doc_type = %s, current_run = %s, status = 'QUEUED', failure_reason = NULL
               WHERE id = %s""",
            (body.doc_type, new_run, doc_id),
        )
        await conn.execute(
            """INSERT INTO jobs (tenant_id, document_id, run_no, kind, payload, dedup_key)
               VALUES (%s, %s, %s, 'process', %s::jsonb, %s)
               ON CONFLICT (dedup_key) DO NOTHING""",
            (
                ctx.tenant_id,
                doc_id,
                new_run,
                json.dumps({"doc_type": body.doc_type}),
                f"process:{doc_id}:{new_run}",
            ),
        )
        await write_audit_event(
            conn,
            tenant_id=ctx.tenant_id,
            actor_type="user",
            actor_id=ctx.user_id,
            action="document.reclassified",
            document_id=doc_id,
            payload={
                "source": "reclassify",
                "old_doc_type": doc["doc_type"],
                "new_doc_type": body.doc_type,
                "run_no": new_run,
            },
            dedup_key=f"reclassify:{doc_id}:{new_run}",
        )

    return ReclassifyResponse(
        document_id=doc_id,
        doc_type=body.doc_type,
        current_run=new_run,
        status="QUEUED",
    )


class BatchCreateRequest(BaseModel):
    items: list[RegisterDocumentRequest] = Field(..., min_length=1, max_length=500)


class BatchCreateResponse(BaseModel):
    batch_id: str
    items: list[RegisterDocumentResponse]


@batch_router.post("", response_model=BatchCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_batch(
    body: BatchCreateRequest,
    ctx: TenantContext = Depends(require_role("uploader")),
    settings: Settings = Depends(get_settings),
    pool=Depends(get_pool),
    storage: ObjectStorage = Depends(get_storage),
) -> BatchCreateResponse:
    results: list[RegisterDocumentResponse] = []
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        t_row = await (
            await conn.execute("SELECT config FROM tenants WHERE id = %s", (ctx.tenant_id,))
        ).fetchone()
        t_cfg = effective_tenant_config(t_row["config"] if t_row else None, settings)
        max_bytes = t_cfg.max_file_mb * 1024 * 1024

        existing_today = 0
        if t_cfg.max_daily_documents is not None:
            daily_row = await (
                await conn.execute(
                    "SELECT count(*) AS cnt FROM documents WHERE created_at >= date_trunc('day', now())"
                )
            ).fetchone()
            existing_today = int(daily_row["cnt"]) if daily_row else 0

        new_count = 0
        for item in body.items:
            if item.size_bytes > max_bytes:
                raise HTTPException(
                    status_code=413, detail=f"File exceeds {t_cfg.max_file_mb} MB limit"
                )
            sha_bytes = bytes.fromhex(item.sha256)
            existing = await (
                await conn.execute(
                    "SELECT id, status, file_key FROM documents WHERE sha256 = %s",
                    (sha_bytes,),
                )
            ).fetchone()
            if existing is not None:
                results.append(
                    RegisterDocumentResponse(
                        document_id=str(existing["id"]),
                        status=existing["status"],
                        duplicate=True,
                        file_key=existing["file_key"],
                        upload_url=None,
                    )
                )
                continue

            new_count += 1
            if (
                t_cfg.max_daily_documents is not None
                and existing_today + new_count > t_cfg.max_daily_documents
            ):
                raise HTTPException(status_code=429, detail="Daily document limit reached")

            doc_id = uuid.uuid4()
            file_key = f"{ctx.tenant_id}/{doc_id}/{_safe_filename(item.filename)}"
            await conn.execute(
                """INSERT INTO documents
                   (id, tenant_id, sha256, file_key, source, uploaded_by, status)
                   VALUES (%s, %s, %s, %s, 'batch', %s, 'AWAITING_UPLOAD')""",
                (doc_id, ctx.tenant_id, sha_bytes, file_key, ctx.user_id),
            )
            results.append(
                RegisterDocumentResponse(
                    document_id=str(doc_id),
                    status="AWAITING_UPLOAD",
                    duplicate=False,
                    file_key=file_key,
                    upload_url=storage.presign_put(
                        file_key, content_type=item.content_type, content_length=item.size_bytes
                    ),
                )
            )

    return BatchCreateResponse(batch_id=str(uuid.uuid4()), items=results)


@batch_router.get("/{batch_id}")
async def get_upload_batch(
    batch_id: uuid.UUID,
    offset: int = 0,
    limit: int = 100,
    ctx: TenantContext = Depends(require_role("uploader")),
    pool=Depends(get_pool),
) -> dict[str, Any]:
    from decimal import Decimal

    bid = str(batch_id)
    capped_limit = max(1, min(limit, 200))
    safe_offset = max(0, offset)

    async with tenant_tx(pool, ctx.tenant_id) as conn:
        rows = await (
            await conn.execute(
                """SELECT d.id, d.status, d.doc_type, d.jurisdiction, d.currency, d.failure_reason,
                          d.filename, d.file_key, d.created_at,
                          rt.id AS review_task_id, rt.status AS review_task_status,
                          rt.decision AS review_task_decision,
                          rt.assigned_to AS review_task_assigned_to, rt.version AS review_task_version,
                          EXISTS (
                              SELECT 1 FROM jobs j
                              WHERE j.document_id = d.id AND j.run_no = d.current_run
                                AND j.kind = 'resume' AND j.status = 'dead'
                          ) AS finalize_failed,
                          e.data, e.signals, e.issues
                   FROM documents d
                   LEFT JOIN LATERAL (
                       SELECT id, status, decision, assigned_to, version
                       FROM review_tasks
                       WHERE document_id = d.id AND run_no = d.current_run
                       ORDER BY round DESC LIMIT 1
                   ) rt ON true
                   LEFT JOIN LATERAL (
                       SELECT data, signals, issues
                       FROM extractions
                       WHERE document_id = d.id AND run_no = d.current_run
                       ORDER BY CASE stage WHEN 'reviewed' THEN 3 WHEN 'escalated' THEN 2 ELSE 1 END DESC,
                                revision DESC
                       LIMIT 1
                   ) e ON true
                   WHERE d.upload_batch_id = %s
                   ORDER BY d.created_at ASC, d.id ASC""",
                (bid,),
            )
        ).fetchall()

    if not rows:
        raise HTTPException(status_code=404, detail="Batch not found")

    by_status: dict[str, int] = {}
    enriched: list[dict[str, Any]] = []
    needs_attention_count = 0
    clean_count = 0
    duplicates_count = 0
    failed_blocked_count = 0
    reviewed_count = 0
    finalizing_count = 0
    finalize_failed_count = 0

    for r in rows:
        st = r["status"]
        by_status[st] = by_status.get(st, 0) + 1
        data = r["data"] or {}
        signals = r["signals"] or {}
        issues = list(r["issues"] or [])
        assessment = assess_batch_row(
            status=st,
            doc_type=r["doc_type"],
            jurisdiction=r.get("jurisdiction") or "GENERIC",
            data=data,
            signals=signals,
            issues=issues,
        )
        tax_lines = data.get("tax_lines") or []
        tax_total = (
            str(sum((Decimal(str(tl.get("amount") or "0")) for tl in tax_lines), Decimal("0")))
            if tax_lines
            else None
        )
        claimed_by_other = bool(
            r["review_task_status"] == "claimed"
            and r["review_task_assigned_to"] is not None
            and str(r["review_task_assigned_to"]) != ctx.user_id
        )
        is_clean = assessment["is_clean"] and not claimed_by_other
        if st in ("APPROVED", "REJECTED"):
            reviewed_count += 1
        if st in ("QUARANTINED", "EGRESS_BLOCKED", "PASSWORD_REQUIRED"):
            failed_blocked_count += 1
        if assessment["is_duplicate"]:
            duplicates_count += 1
        if st == "NEEDS_REVIEW":
            if r["finalize_failed"]:
                finalize_failed_count += 1
            if (
                r["review_task_status"] == "resolved"
                and r["review_task_decision"] == "approve"
                and not r["finalize_failed"]
            ):
                finalizing_count += 1
            elif is_clean:
                clean_count += 1
            else:
                needs_attention_count += 1

        fallback_name = r["file_key"].rsplit("/", 1)[-1] if r["file_key"] else str(r["id"])
        enriched.append(
            {
                "document_id": str(r["id"]),
                "filename": r["filename"] or fallback_name,
                "status": st,
                "doc_type": r["doc_type"],
                "review_task_id": str(r["review_task_id"]) if r["review_task_id"] else None,
                "review_task_status": r["review_task_status"],
                "review_task_version": r["review_task_version"],
                "review_task_claimed_by_other": claimed_by_other,
                "supplier": data.get("supplier_name"),
                "invoice_number": data.get("invoice_number"),
                "date": data.get("invoice_date"),
                "currency": data.get("currency") or r["currency"],
                "total": data.get("grand_total"),
                "tax_total": tax_total,
                "hard_flag_count": assessment["hard_flag_count"],
                "soft_flag_count": assessment["soft_flag_count"],
                "not_evaluated_flag_count": assessment["not_evaluated_flag_count"],
                "lowest_field_confidence": assessment["lowest_field_confidence"],
                "is_clean": is_clean,
                "is_duplicate": assessment["is_duplicate"],
                "attention_reason": (
                    None
                    if is_clean
                    else (
                        "claimed by another reviewer"
                        if claimed_by_other
                        else assessment["refusal_reason"]
                    )
                ),
                "failure_reason": r["failure_reason"],
                "issues": issues,
                "data": data if data else None,
            }
        )

    def _sort_key(item: dict[str, Any]) -> tuple[int, str]:
        st = item["status"]
        if st == "NEEDS_REVIEW" and not item["is_clean"]:
            return (0, item["document_id"])
        if st in ("QUARANTINED", "EGRESS_BLOCKED", "PASSWORD_REQUIRED"):
            return (1, item["document_id"])
        if st == "NEEDS_REVIEW" and item["is_clean"]:
            return (2, item["document_id"])
        if st in ("QUEUED", "PROCESSING", "AWAITING_UPLOAD"):
            return (3, item["document_id"])
        return (4, item["document_id"])

    enriched.sort(key=_sort_key)
    page_items = enriched[safe_offset : safe_offset + capped_limit]

    return {
        "batch_id": bid,
        "counts": {
            "all": len(enriched),
            "needs_attention": needs_attention_count,
            "clean": clean_count,
            "duplicates": duplicates_count,
            "failed_blocked": failed_blocked_count,
            "reviewed": reviewed_count,
            "by_status": by_status,
        },
        "total": len(enriched),
        "offset": safe_offset,
        "limit": capped_limit,
        "finalizing_count": finalizing_count,
        "finalize_failed_count": finalize_failed_count,
        "items": page_items,
    }
