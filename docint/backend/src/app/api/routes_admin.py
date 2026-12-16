"""Admin endpoints for per-tenant configuration and tenant-scoped user management."""

import json
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field

from app.api.auth import TenantContext, hash_password
from app.api.deps import get_pool, get_settings, get_storage, require_role, tenant_tx
from app.audit import write_audit_event
from app.audit_export import AuditExportExistsError, export_audit_log_write_once
from app.core.config import Settings
from app.extraction.egress import (
    allow_remote_egress_from_env,
    is_remote_llm_endpoint,
    llm_endpoint_host,
)
from app.observability import get_stage_metrics_summary
from app.reconciliation import reconcile_tenant_outbox
from app.sinks.tally import TallyExportSink

router = APIRouter(prefix="/admin", tags=["admin"])


class TenantConfigPayload(BaseModel):
    max_file_mb: int = Field(..., ge=1, le=100)
    max_pages: int = Field(..., ge=1, le=50)
    max_daily_documents: int | None = Field(default=None, ge=1, le=100_000)
    auto_approve: bool = False
    approver_amount_threshold: str | None = Field(default=None, max_length=32)


class TenantConfigResponse(BaseModel):
    tenant_id: str
    name: str
    config: TenantConfigPayload


class CreateUserRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=120)
    password: str = Field(..., min_length=8, max_length=200)
    role: Literal["uploader", "reviewer", "approver", "admin"]


class UserResponse(BaseModel):
    id: str
    tenant_id: str
    username: str
    role: str
    active: bool


def effective_tenant_config(raw: dict[str, Any] | None, settings: Settings) -> TenantConfigPayload:
    cfg = raw or {}
    return TenantConfigPayload(
        max_file_mb=int(cfg.get("max_file_mb", settings.max_file_mb)),
        max_pages=int(cfg.get("max_pages", settings.max_pages)),
        max_daily_documents=cfg.get("max_daily_documents"),
        auto_approve=bool(cfg.get("auto_approve", settings.auto_approve)),
        approver_amount_threshold=cfg.get("approver_amount_threshold"),
    )


@router.get("/tenant-config", response_model=TenantConfigResponse)
async def get_tenant_config(
    ctx: TenantContext = Depends(require_role("admin")),
    settings: Settings = Depends(get_settings),
    pool=Depends(get_pool),
) -> TenantConfigResponse:
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        row = await (
            await conn.execute("SELECT id, name, config FROM tenants WHERE id = %s", (ctx.tenant_id,))
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return TenantConfigResponse(
        tenant_id=str(row["id"]),
        name=row["name"],
        config=effective_tenant_config(row["config"], settings),
    )


@router.put("/tenant-config", response_model=TenantConfigResponse)
async def update_tenant_config(
    body: TenantConfigPayload,
    ctx: TenantContext = Depends(require_role("admin")),
    pool=Depends(get_pool),
) -> TenantConfigResponse:
    new_cfg = body.model_dump(mode="json")
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        row = await (
            await conn.execute(
                "SELECT id, name, config FROM tenants WHERE id = %s FOR UPDATE",
                (ctx.tenant_id,),
            )
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Tenant not found")
        old_cfg = row["config"] or {}
        await conn.execute(
            "UPDATE tenants SET config = %s::jsonb WHERE id = %s",
            (json.dumps(new_cfg), ctx.tenant_id),
        )
        await write_audit_event(
            conn,
            tenant_id=ctx.tenant_id,
            actor_type="user",
            actor_id=ctx.user_id,
            action="config.changed",
            payload={"old": old_cfg, "new": new_cfg},
        )
    return TenantConfigResponse(
        tenant_id=str(row["id"]),
        name=row["name"],
        config=body,
    )


@router.get("/users", response_model=list[UserResponse])
async def list_users(
    ctx: TenantContext = Depends(require_role("admin")),
    pool=Depends(get_pool),
) -> list[UserResponse]:
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        rows = await (
            await conn.execute(
                "SELECT id, tenant_id, username, role, active FROM users ORDER BY created_at ASC"
            )
        ).fetchall()
    return [
        UserResponse(
            id=str(r["id"]),
            tenant_id=str(r["tenant_id"]),
            username=r["username"],
            role=r["role"],
            active=bool(r["active"]),
        )
        for r in rows
    ]


@router.post("/users", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: CreateUserRequest,
    ctx: TenantContext = Depends(require_role("admin")),
    pool=Depends(get_pool),
) -> UserResponse:
    user_id = uuid.uuid4()
    pw_hash = hash_password(body.password)
    try:
        async with tenant_tx(pool, ctx.tenant_id) as conn:
            await conn.execute(
                """INSERT INTO users (id, tenant_id, username, password_hash, role)
                   VALUES (%s, %s, %s, %s, %s)""",
                (user_id, ctx.tenant_id, body.username.strip(), pw_hash, body.role),
            )
    except UniqueViolation as exc:
        raise HTTPException(status_code=409, detail="Username already exists") from exc
    return UserResponse(
        id=str(user_id),
        tenant_id=ctx.tenant_id,
        username=body.username.strip(),
        role=body.role,
        active=True,
    )


class DeadLetterJobItem(BaseModel):
    job_id: int
    document_id: str
    run_no: int
    kind: str
    attempts: int
    max_attempts: int
    last_error: str | None
    document_status: str
    failure_reason: str | None
    created_at: str


class DocumentActionResponse(BaseModel):
    document_id: str
    status: str
    run_no: int
    job_id: int


class FailureReasonCount(BaseModel):
    error: str
    count: int


class QueueDashboardResponse(BaseModel):
    jobs_by_status: dict[str, int]
    documents_by_status: dict[str, int]
    oldest_queued_age_seconds: float | None
    dead_letter_count: int
    failure_reasons: list[FailureReasonCount]


class EgressBlockedItem(BaseModel):
    document_id: str
    current_run: int
    failure_reason: str | None
    created_at: str


class EgressBlockedResponse(BaseModel):
    release_allowed: bool
    endpoint_host: str
    items: list[EgressBlockedItem]


def _egress_release_allowed(settings: Settings) -> tuple[bool, str]:
    host = llm_endpoint_host()
    remote = is_remote_llm_endpoint(
        settings.llm_provider,
        allowed_hosts=settings.llm_allowed_hosts,
    )
    allowed = (
        (not remote)
        or settings.allow_remote_llm_on_real_data
        or allow_remote_egress_from_env()
    )
    return allowed, host


def _parse_uuid(raw: str, label: str = "document_id") -> str:
    try:
        return str(uuid.UUID(raw))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid {label}") from exc


@router.get("/dead-letter", response_model=list[DeadLetterJobItem])
async def list_dead_letter_jobs(
    limit: int = 100,
    ctx: TenantContext = Depends(require_role("admin")),
    pool=Depends(get_pool),
) -> list[DeadLetterJobItem]:
    capped_limit = max(1, min(limit, 500))
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        rows = await (
            await conn.execute(
                """SELECT j.id AS job_id, j.document_id, j.run_no, j.kind, j.attempts,
                          j.max_attempts, j.last_error, d.status AS document_status,
                          d.failure_reason, j.created_at
                   FROM jobs j
                   JOIN documents d ON d.id = j.document_id
                   WHERE j.status = 'dead'
                   ORDER BY j.id DESC
                   LIMIT %s""",
                (capped_limit,),
            )
        ).fetchall()
    return [
        DeadLetterJobItem(
            job_id=int(r["job_id"]),
            document_id=str(r["document_id"]),
            run_no=int(r["run_no"]),
            kind=r["kind"],
            attempts=int(r["attempts"]),
            max_attempts=int(r["max_attempts"]),
            last_error=r["last_error"],
            document_status=r["document_status"],
            failure_reason=r["failure_reason"],
            created_at=r["created_at"].isoformat(),
        )
        for r in rows
    ]


@router.post("/documents/{document_id}/retry", response_model=DocumentActionResponse)
async def retry_document(
    document_id: str,
    ctx: TenantContext = Depends(require_role("admin")),
    pool=Depends(get_pool),
) -> DocumentActionResponse:
    doc_uuid = _parse_uuid(document_id)
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        doc = await (
            await conn.execute(
                "SELECT id, status, current_run FROM documents WHERE id = %s FOR UPDATE",
                (doc_uuid,),
            )
        ).fetchone()
        if doc is None:
            raise HTTPException(status_code=404, detail="Document not found")
        if doc["status"] == "AWAITING_UPLOAD":
            raise HTTPException(status_code=409, detail="Document upload not completed")
        if doc["status"] == "PROCESSING":
            raise HTTPException(status_code=409, detail="Document is currently processing")
        if doc["status"] == "EGRESS_BLOCKED":
            raise HTTPException(
                status_code=409,
                detail="Use /release-egress for egress-blocked documents",
            )

        dead_job = await (
            await conn.execute(
                """SELECT id, run_no, kind FROM jobs
                   WHERE document_id = %s AND status = 'dead'
                   ORDER BY id DESC LIMIT 1 FOR UPDATE""",
                (doc_uuid,),
            )
        ).fetchone()

        if dead_job is not None:
            job_id = int(dead_job["id"])
            run_no = int(dead_job["run_no"])
            await conn.execute(
                """UPDATE jobs
                   SET status = 'queued', attempts = 0, available_at = now(), last_error = NULL
                   WHERE id = %s""",
                (job_id,),
            )
            next_doc_status = "NEEDS_REVIEW" if dead_job["kind"] == "resume" else "QUEUED"
            await conn.execute(
                "UPDATE documents SET status = %s, failure_reason = NULL WHERE id = %s",
                (next_doc_status, doc_uuid),
            )
        else:
            if doc["status"] != "QUARANTINED":
                raise HTTPException(
                    status_code=409,
                    detail="No dead job found; use /reprocess for non-quarantined documents",
                )
            run_no = int(doc["current_run"]) + 1
            next_doc_status = "QUEUED"
            await conn.execute(
                """UPDATE documents
                   SET status = 'QUEUED', current_run = %s, failure_reason = NULL
                   WHERE id = %s""",
                (run_no, doc_uuid),
            )
            inserted = await (
                await conn.execute(
                    """INSERT INTO jobs (tenant_id, document_id, run_no, kind, dedup_key)
                       VALUES (%s, %s, %s, 'process', %s)
                       RETURNING id""",
                    (ctx.tenant_id, doc_uuid, run_no, f"process:{doc_uuid}:{run_no}"),
                )
            ).fetchone()
            job_id = int(inserted["id"])

        await write_audit_event(
            conn,
            tenant_id=ctx.tenant_id,
            actor_type="user",
            actor_id=ctx.user_id,
            action="document.retried",
            document_id=doc_uuid,
            payload={"run_no": run_no, "job_id": job_id},
        )
    return DocumentActionResponse(
        document_id=doc_uuid, status=next_doc_status, run_no=run_no, job_id=job_id
    )


@router.post("/documents/{document_id}/reprocess", response_model=DocumentActionResponse)
async def reprocess_document(
    document_id: str,
    ctx: TenantContext = Depends(require_role("admin")),
    pool=Depends(get_pool),
) -> DocumentActionResponse:
    doc_uuid = _parse_uuid(document_id)
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        doc = await (
            await conn.execute(
                "SELECT id, status, current_run FROM documents WHERE id = %s FOR UPDATE",
                (doc_uuid,),
            )
        ).fetchone()
        if doc is None:
            raise HTTPException(status_code=404, detail="Document not found")
        if doc["status"] == "AWAITING_UPLOAD":
            raise HTTPException(status_code=409, detail="Document upload not completed")
        if doc["status"] == "PROCESSING":
            raise HTTPException(status_code=409, detail="Document is currently processing")
        if doc["status"] == "EGRESS_BLOCKED":
            raise HTTPException(
                status_code=409,
                detail="Use /release-egress for egress-blocked documents",
            )

        new_run = int(doc["current_run"]) + 1
        await conn.execute(
            """UPDATE documents
               SET status = 'QUEUED', current_run = %s, failure_reason = NULL
               WHERE id = %s""",
            (new_run, doc_uuid),
        )
        inserted = await (
            await conn.execute(
                """INSERT INTO jobs (tenant_id, document_id, run_no, kind, dedup_key)
                   VALUES (%s, %s, %s, 'process', %s)
                   RETURNING id""",
                (ctx.tenant_id, doc_uuid, new_run, f"process:{doc_uuid}:{new_run}"),
            )
        ).fetchone()
        job_id = int(inserted["id"])
        await write_audit_event(
            conn,
            tenant_id=ctx.tenant_id,
            actor_type="user",
            actor_id=ctx.user_id,
            action="document.reprocessed",
            document_id=doc_uuid,
            payload={"run_no": new_run, "job_id": job_id},
        )
    return DocumentActionResponse(
        document_id=doc_uuid, status="QUEUED", run_no=new_run, job_id=job_id
    )


@router.get("/dashboard/queues", response_model=QueueDashboardResponse)
async def get_queue_dashboard(
    ctx: TenantContext = Depends(require_role("admin")),
    pool=Depends(get_pool),
) -> QueueDashboardResponse:
    jobs_by_status = {"queued": 0, "running": 0, "done": 0, "dead": 0}
    documents_by_status = {
        "AWAITING_UPLOAD": 0,
        "QUEUED": 0,
        "PROCESSING": 0,
        "NEEDS_REVIEW": 0,
        "APPROVED": 0,
        "REJECTED": 0,
        "QUARANTINED": 0,
        "EGRESS_BLOCKED": 0,
    }
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        job_rows = await (
            await conn.execute("SELECT status, count(*) AS cnt FROM jobs GROUP BY status")
        ).fetchall()
        for r in job_rows:
            jobs_by_status[r["status"]] = int(r["cnt"])

        doc_rows = await (
            await conn.execute("SELECT status, count(*) AS cnt FROM documents GROUP BY status")
        ).fetchall()
        for r in doc_rows:
            documents_by_status[r["status"]] = int(r["cnt"])

        age_row = await (
            await conn.execute(
                """SELECT EXTRACT(EPOCH FROM (now() - min(created_at))) AS age_sec
                   FROM jobs WHERE status = 'queued'"""
            )
        ).fetchone()
        oldest_age = float(age_row["age_sec"]) if age_row and age_row["age_sec"] is not None else None

        reason_rows = await (
            await conn.execute(
                """SELECT coalesce(last_error, 'unknown') AS err, count(*) AS cnt
                   FROM jobs
                   WHERE status = 'dead'
                   GROUP BY coalesce(last_error, 'unknown')
                   ORDER BY cnt DESC, err ASC
                   LIMIT 20"""
            )
        ).fetchall()

    return QueueDashboardResponse(
        jobs_by_status=jobs_by_status,
        documents_by_status=documents_by_status,
        oldest_queued_age_seconds=oldest_age,
        dead_letter_count=jobs_by_status["dead"],
        failure_reasons=[
            FailureReasonCount(error=r["err"], count=int(r["cnt"])) for r in reason_rows
        ],
    )


@router.get("/egress-blocked", response_model=EgressBlockedResponse)
async def list_egress_blocked_documents(
    limit: int = 100,
    ctx: TenantContext = Depends(require_role("admin")),
    settings: Settings = Depends(get_settings),
    pool=Depends(get_pool),
) -> EgressBlockedResponse:
    capped_limit = max(1, min(limit, 500))
    allowed, host = _egress_release_allowed(settings)
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        rows = await (
            await conn.execute(
                """SELECT id, current_run, failure_reason, created_at
                   FROM documents
                   WHERE status = 'EGRESS_BLOCKED'
                   ORDER BY created_at DESC, id DESC
                   LIMIT %s""",
                (capped_limit,),
            )
        ).fetchall()
    return EgressBlockedResponse(
        release_allowed=allowed,
        endpoint_host=host,
        items=[
            EgressBlockedItem(
                document_id=str(r["id"]),
                current_run=int(r["current_run"]),
                failure_reason=r["failure_reason"],
                created_at=r["created_at"].isoformat(),
            )
            for r in rows
        ],
    )


@router.post("/documents/{document_id}/release-egress", response_model=DocumentActionResponse)
async def release_egress_blocked_document(
    document_id: str,
    ctx: TenantContext = Depends(require_role("admin")),
    settings: Settings = Depends(get_settings),
    pool=Depends(get_pool),
) -> DocumentActionResponse:
    doc_uuid = _parse_uuid(document_id)
    allowed, host = _egress_release_allowed(settings)
    if not allowed:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Remote endpoint '{host}' is not approved in config. "
                f"Set ALLOW_REMOTE_LLM_ON_REAL_DATA=true or add '{host}' to LLM_ALLOWED_HOSTS."
            ),
        )
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        doc = await (
            await conn.execute(
                "SELECT id, status, current_run FROM documents WHERE id = %s FOR UPDATE",
                (doc_uuid,),
            )
        ).fetchone()
        if doc is None:
            raise HTTPException(status_code=404, detail="Document not found")
        if doc["status"] != "EGRESS_BLOCKED":
            raise HTTPException(
                status_code=409,
                detail="Document is not in EGRESS_BLOCKED status",
            )
        run_no = int(doc["current_run"]) + 1
        await conn.execute(
            """UPDATE documents
               SET status = 'QUEUED', current_run = %s, failure_reason = NULL
               WHERE id = %s""",
            (run_no, doc_uuid),
        )
        inserted = await (
            await conn.execute(
                """INSERT INTO jobs (tenant_id, document_id, run_no, kind, dedup_key)
                   VALUES (%s, %s, %s, 'process', %s)
                   RETURNING id""",
                (ctx.tenant_id, doc_uuid, run_no, f"process:{doc_uuid}:{run_no}"),
            )
        ).fetchone()
        job_id = int(inserted["id"])
        await write_audit_event(
            conn,
            tenant_id=ctx.tenant_id,
            actor_type="user",
            actor_id=ctx.user_id,
            action="egress.released",
            document_id=doc_uuid,
            payload={"endpoint_host": host, "run_no": run_no, "job_id": job_id},
        )
    return DocumentActionResponse(
        document_id=doc_uuid, status="QUEUED", run_no=run_no, job_id=job_id
    )


class AuditExportRequest(BaseModel):
    batch_label: str = Field(..., min_length=1, max_length=120)


class AuditExportResponse(BaseModel):
    object_key: str
    manifest_key: str
    sha256: str
    row_count: int


@router.get("/reconciliation")
async def get_reconciliation(
    ctx: TenantContext = Depends(require_role("admin")),
    settings: Settings = Depends(get_settings),
    pool=Depends(get_pool),
) -> dict[str, Any]:
    sink = TallyExportSink(
        url=settings.tally_url,
        company=settings.tally_company,
        timeout_seconds=settings.tally_timeout_seconds,
        allowed_hosts=settings.tally_allowed_hosts,
    )
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        report = await reconcile_tenant_outbox(conn, sink)
    return report.to_dict()


@router.post("/audit-export", response_model=AuditExportResponse, status_code=status.HTTP_201_CREATED)
async def create_audit_export(
    body: AuditExportRequest,
    ctx: TenantContext = Depends(require_role("admin")),
    pool=Depends(get_pool),
    storage=Depends(get_storage),
) -> AuditExportResponse:
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        try:
            res = await export_audit_log_write_once(
                conn, storage, tenant_id=ctx.tenant_id, batch_label=body.batch_label
            )
        except AuditExportExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return AuditExportResponse(
        object_key=res.object_key,
        manifest_key=res.manifest_key,
        sha256=res.sha256,
        row_count=res.row_count,
    )


@router.get("/metrics")
async def get_pipeline_metrics(
    ctx: TenantContext = Depends(require_role("admin")),
) -> dict[str, Any]:
    """Return stage-by-stage timing and token telemetry summary (P4.1)."""
    return {"stages": get_stage_metrics_summary()}
