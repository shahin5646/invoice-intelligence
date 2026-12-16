"""Review queue and atomic decision endpoints (never imports or calls the graph)."""

import copy
import json
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError

from app.api.auth import ROLE_ORDER, TenantContext
from app.api.batch_helpers import assess_batch_row
from app.api.deps import get_pool, get_settings, require_role, tenant_tx
from app.audit import write_audit_event
from app.core.config import Settings
from app.extraction.normalize import Invoice
from app.rules.packs.bd_vat import BDVatPack
from app.rules.packs.generic import GenericPack
from app.rules.registry import RuleContext
from app.rules.runner import validate_invoice
from app.vendor_memory import load_vendor_master_for_validation, record_approved_corrections

router = APIRouter(prefix="/review-tasks", tags=["review"])
bulk_review_router = APIRouter(prefix="/review", tags=["review"])

ReasonCode = Literal["ocr_misread", "wrong_field", "missing", "hallucinated", "other"]
RejectReasonCode = Literal["not_an_invoice", "duplicate", "unreadable", "wrong_company", "other"]


class CorrectionInput(BaseModel):
    field_path: str = Field(..., min_length=1, max_length=128)
    new_value: Any
    reason_code: ReasonCode


class DecisionRequest(BaseModel):
    version: int = Field(..., ge=1)
    decision: Literal["approve", "reject"]
    corrections: list[CorrectionInput] = Field(default_factory=list)
    override_reason: str | None = Field(default=None, max_length=500)
    active_seconds: int | None = Field(default=None, ge=0)


class DecisionResponse(BaseModel):
    task_id: str
    document_id: str
    status: str
    decision: str
    version: int
    extraction_id: str | None = None
    issues: list[dict[str, Any]] = Field(default_factory=list)


def _pack_for(code: str):
    return BDVatPack() if code == "BD-VAT" else GenericPack()


def _get_path(data: dict[str, Any], path: str) -> Any:
    cur: Any = data
    for part in path.split("."):
        if isinstance(cur, list) and part.isdigit():
            idx = int(part)
            cur = cur[idx] if 0 <= idx < len(cur) else None
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _set_path(data: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    cur: Any = data
    for part in parts[:-1]:
        if isinstance(cur, list) and part.isdigit():
            cur = cur[int(part)]
        elif isinstance(cur, dict):
            cur = cur.setdefault(part, {})
        else:
            raise HTTPException(status_code=422, detail=f"Invalid field_path: {path}")
    last = parts[-1]
    if isinstance(cur, list) and last.isdigit():
        idx = int(last)
        if not (0 <= idx < len(cur)):
            raise HTTPException(status_code=422, detail=f"Invalid field_path index: {path}")
        cur[idx] = value
    elif isinstance(cur, dict):
        cur[last] = value
    else:
        raise HTTPException(status_code=422, detail=f"Invalid field_path: {path}")


def _build_fields_view(ext: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not ext:
        return []
    data = ext["data"] or {}
    signals = ext["signals"] or {}
    sig_fields = signals.get("fields", {})
    issues = ext["issues"] or []
    field_rules: dict[str, list[str]] = {}
    for issue in issues:
        for f in issue.get("fields", ()):
            field_rules.setdefault(f, []).append(issue["rule_id"])

    currency = data.get("currency")
    result: list[dict[str, Any]] = []
    for key, val in data.items():
        if key == "line_items" or isinstance(val, (list, dict)):
            continue
        info = sig_fields.get(key, {})
        flags = list(dict.fromkeys([*info.get("flags", ()), *field_rules.get(key, ())]))
        result.append(
            {
                "path": key,
                "value": None if val is None else str(val),
                "printed": info.get("printed"),
                "currency": currency,
                "evidence": list(info.get("boxes", ())),
                "flags": flags,
                "source": info.get("source", "model"),
            }
        )
    return result


@router.get("")
async def list_review_tasks(
    status: Literal["open", "claimed", "resolved"] | None = Query(default=None),
    assigned_to: uuid.UUID | None = Query(default=None),
    level: int | None = Query(default=None, ge=1, le=2),
    ctx: TenantContext = Depends(require_role("reviewer")),
    pool=Depends(get_pool),
) -> dict[str, Any]:
    clauses = ["1=1"]
    params: list[Any] = []
    if status is not None:
        clauses.append("rt.status = %s")
        params.append(status)
    if assigned_to is not None:
        clauses.append("rt.assigned_to = %s")
        params.append(str(assigned_to))
    if level is not None:
        clauses.append("rt.level = %s")
        params.append(level)

    sql = f"""
        SELECT rt.id, rt.document_id, rt.run_no, rt.round, rt.level, rt.status,
               rt.assigned_to, rt.flagged, rt.decision, rt.version, rt.created_at,
               d.doc_type, d.jurisdiction, d.status AS document_status
        FROM review_tasks rt
        JOIN documents d ON d.id = rt.document_id
        WHERE {" AND ".join(clauses)}
        ORDER BY rt.level DESC, rt.created_at ASC
    """
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        rows = await (await conn.execute(sql, tuple(params))).fetchall()

    items = [
        {
            "id": str(r["id"]),
            "document_id": str(r["document_id"]),
            "run_no": r["run_no"],
            "round": r["round"],
            "level": r["level"],
            "status": r["status"],
            "assigned_to": str(r["assigned_to"]) if r["assigned_to"] else None,
            "flagged": list(r["flagged"] or []),
            "decision": r["decision"],
            "version": r["version"],
            "created_at": r["created_at"].isoformat(),
            "doc_type": r["doc_type"],
            "jurisdiction": r["jurisdiction"],
            "document_status": r["document_status"],
        }
        for r in rows
    ]
    return {"items": items}


@router.get("/{task_id}")
async def get_review_task(
    task_id: uuid.UUID,
    ctx: TenantContext = Depends(require_role("reviewer")),
    pool=Depends(get_pool),
) -> dict[str, Any]:
    tid = str(task_id)
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        task = await (
            await conn.execute(
                """SELECT id, document_id, run_no, round, level, extraction_id,
                          status, assigned_to, flagged, decision, override_reason,
                          version, active_seconds, created_at, resolved_at
                   FROM review_tasks WHERE id = %s""",
                (tid,),
            )
        ).fetchone()
        if task is None:
            raise HTTPException(status_code=404, detail="Review task not found")

        doc = await (
            await conn.execute(
                """SELECT id, status, doc_type, jurisdiction, currency, current_run, failure_reason
                   FROM documents WHERE id = %s""",
                (task["document_id"],),
            )
        ).fetchone()

        ext = await (
            await conn.execute(
                """SELECT id, stage, revision, schema_version, prompt_version, model,
                          data, signals, issues
                   FROM extractions
                   WHERE document_id = %s AND run_no = %s
                   ORDER BY CASE stage WHEN 'reviewed' THEN 3 WHEN 'escalated' THEN 2 ELSE 1 END DESC,
                            revision DESC
                   LIMIT 1""",
                (task["document_id"], task["run_no"]),
            )
        ).fetchone()

        corr_rows = await (
            await conn.execute(
                """SELECT field_path, old_value, new_value, reason_code, user_id, created_at
                   FROM corrections WHERE review_task_id = %s ORDER BY created_at ASC""",
                (tid,),
            )
        ).fetchall()

        if task["status"] == "open":
            await write_audit_event(
                conn,
                tenant_id=ctx.tenant_id,
                actor_type="user",
                actor_id=ctx.user_id,
                action="review.opened",
                document_id=str(task["document_id"]),
                payload={"task_id": tid, "round": task["round"], "level": task["level"]},
                dedup_key=f"review-open:{tid}:{ctx.user_id}",
            )

    issues_out = list(ext["issues"] or []) if ext else []
    if ext is None or not ext["data"] or doc["failure_reason"] == "scanned document; OCR is off in demo mode":
        if not any(i.get("rule_id") == "NO_DATA" for i in issues_out):
            issues_out.insert(
                0,
                {
                    "rule_id": "NO_DATA",
                    "severity": "hard",
                    "fields": [],
                    "message": "no data extracted",
                },
            )

    issues_out = list(ext["issues"] or []) if ext else []
    if (
        ext is None
        or not ext["data"]
        or (doc is not None and doc["failure_reason"] == "scanned document; OCR is off in demo mode")
    ):
        if not any(i.get("rule_id") == "NO_DATA" for i in issues_out):
            issues_out.insert(
                0,
                {
                    "rule_id": "NO_DATA",
                    "severity": "hard",
                    "fields": [],
                    "message": "no data extracted",
                },
            )

    return {
        "id": str(task["id"]),
        "document_id": str(task["document_id"]),
        "run_no": task["run_no"],
        "round": task["round"],
        "level": task["level"],
        "status": task["status"],
        "assigned_to": str(task["assigned_to"]) if task["assigned_to"] else None,
        "flagged": list(task["flagged"] or []),
        "decision": task["decision"],
        "override_reason": task["override_reason"],
        "version": task["version"],
        "active_seconds": task["active_seconds"],
        "created_at": task["created_at"].isoformat(),
        "resolved_at": task["resolved_at"].isoformat() if task["resolved_at"] else None,
        "document": {
            "id": str(doc["id"]),
            "status": doc["status"],
            "doc_type": doc["doc_type"],
            "jurisdiction": doc["jurisdiction"],
            "currency": doc["currency"],
            "current_run": doc["current_run"],
            "failure_reason": doc["failure_reason"],
        },
        "fields": _build_fields_view(ext),
        "data": ext["data"] if ext else None,
        "issues": issues_out,
        "corrections": [
            {
                "field_path": c["field_path"],
                "old_value": c["old_value"],
                "new_value": c["new_value"],
                "reason_code": c["reason_code"],
                "user_id": str(c["user_id"]),
                "created_at": c["created_at"].isoformat(),
            }
            for c in corr_rows
        ],
    }


@router.post("/{task_id}/decision", response_model=DecisionResponse)
async def submit_decision(
    task_id: uuid.UUID,
    body: DecisionRequest,
    ctx: TenantContext = Depends(require_role("reviewer")),
    pool=Depends(get_pool),
) -> DecisionResponse:
    tid = str(task_id)
    override_reason = body.override_reason.strip() if body.override_reason else None

    async with tenant_tx(pool, ctx.tenant_id) as conn:
        task = await (
            await conn.execute(
                """SELECT id, document_id, run_no, round, level, extraction_id, status, version
                   FROM review_tasks WHERE id = %s FOR UPDATE""",
                (tid,),
            )
        ).fetchone()
        if task is None:
            raise HTTPException(status_code=404, detail="Review task not found")

        if task["level"] == 2 and ROLE_ORDER.get(ctx.role, 0) < ROLE_ORDER["approver"]:
            raise HTTPException(status_code=403, detail="Level 2 task requires approver role")

        if task["status"] == "resolved" or body.version != task["version"]:
            raise HTTPException(status_code=409, detail="Version conflict or task already resolved")

        doc = await (
            await conn.execute(
                "SELECT id, jurisdiction, failure_reason FROM documents WHERE id = %s",
                (task["document_id"],),
            )
        ).fetchone()
        jurisdiction = (doc["jurisdiction"] if doc else None) or "GENERIC"

        ext = await (
            await conn.execute(
                """SELECT id, schema_version, prompt_version, model, data, signals, issues
                   FROM extractions
                   WHERE document_id = %s AND run_no = %s
                   ORDER BY CASE stage WHEN 'reviewed' THEN 3 WHEN 'escalated' THEN 2 ELSE 1 END DESC,
                            revision DESC
                   LIMIT 1""",
                (task["document_id"], task["run_no"]),
            )
        ).fetchone()

        if body.decision == "approve" and (
            ext is None
            or not ext["data"]
            or (doc is not None and doc["failure_reason"] == "scanned document; OCR is off in demo mode")
        ):
            raise HTTPException(status_code=422, detail="Cannot approve: no data extracted")

        reviewed_ext_id = str(ext["id"]) if ext else None
        issues_json: list[dict[str, Any]] = list(ext["issues"] or []) if ext else []

        if ext is not None:
            data_copy = copy.deepcopy(ext["data"] or {})
            signals_copy = copy.deepcopy(ext["signals"] or {})
            sig_fields = signals_copy.setdefault("fields", {})
            norm_flags_copy = signals_copy.get("norm_flags")

            for corr in body.corrections:
                old_val = _get_path(data_copy, corr.field_path)
                _set_path(data_copy, corr.field_path, corr.new_value)
                field_sig = sig_fields.setdefault(corr.field_path, {})
                field_sig["source"] = "human"
                # Human-typed fields skip V20 evidence check and stale norm flags
                field_sig["flags"] = []
                if isinstance(norm_flags_copy, dict):
                    norm_flags_copy.pop(corr.field_path, None)
                await conn.execute(
                    """INSERT INTO corrections
                       (id, tenant_id, review_task_id, field_path, old_value, new_value, reason_code, user_id)
                       VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s)""",
                    (
                        uuid.uuid4(),
                        ctx.tenant_id,
                        tid,
                        corr.field_path,
                        json.dumps(old_val),
                        json.dumps(corr.new_value),
                        corr.reason_code,
                        ctx.user_id,
                    ),
                )

            if body.corrections:
                await write_audit_event(
                    conn,
                    tenant_id=ctx.tenant_id,
                    actor_type="user",
                    actor_id=ctx.user_id,
                    action="correction.applied",
                    document_id=str(task["document_id"]),
                    payload={
                        "task_id": tid,
                        "count": len(body.corrections),
                        "fields": [c.field_path for c in body.corrections],
                    },
                    dedup_key=f"corr:{tid}:{task['version']}",
                )

            try:
                inv = Invoice.model_validate(data_copy)
            except ValidationError as exc:
                raise HTTPException(status_code=422, detail=f"Invalid corrected invoice: {exc}") from exc

            ev_flags = {
                p: tuple(info.get("flags", ()))
                for p, info in sig_fields.items()
                if info.get("source") != "human"
            }
            key_rows = await (
                await conn.execute(
                    """SELECT jurisdiction, supplier_key, invoice_no, fiscal_year
                       FROM invoice_keys WHERE document_id <> %s""",
                    (task["document_id"],),
                )
            ).fetchall()
            existing_keys = frozenset(
                (r["jurisdiction"], r["supplier_key"], r["invoice_no"], r["fiscal_year"])
                for r in key_rows
            )
            vm_tax, vm_name, vm_aliases = await load_vendor_master_for_validation(
                conn, supplier_tax_id=inv.supplier_tax_id
            )
            rule_ctx = RuleContext(
                jurisdiction=jurisdiction,
                existing_business_keys=existing_keys,
                evidence_flags=ev_flags,
                norm_flags=signals_copy.get("norm_flags", {}),
                vendor_master_tax_id=vm_tax,
                vendor_master_name=vm_name,
                vendor_master_aliases=vm_aliases,
            )
            issues = validate_invoice(inv, rule_ctx, _pack_for(jurisdiction))
            issues_json = [
                {
                    "rule_id": i.rule_id,
                    "severity": i.severity,
                    "fields": list(i.fields),
                    "message": i.message,
                }
                for i in issues
            ]

            new_ext_id = uuid.uuid4()
            row = await (
                await conn.execute(
                    """INSERT INTO extractions
                       (id, tenant_id, document_id, run_no, stage, revision,
                        schema_version, prompt_version, model, data, signals, issues)
                       VALUES (%s, %s, %s, %s, 'reviewed', %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb)
                       ON CONFLICT (document_id, run_no, stage, revision)
                       DO UPDATE SET data = EXCLUDED.data,
                                     signals = EXCLUDED.signals,
                                     issues = EXCLUDED.issues
                       RETURNING id""",
                    (
                        new_ext_id,
                        ctx.tenant_id,
                        task["document_id"],
                        task["run_no"],
                        task["round"],
                        ext["schema_version"],
                        ext["prompt_version"],
                        ext["model"],
                        json.dumps(data_copy),
                        json.dumps(signals_copy),
                        json.dumps(issues_json),
                    ),
                )
            ).fetchone()
            reviewed_ext_id = str(row["id"])

        has_hard = any(i.get("severity") == "hard" for i in issues_json)
        if body.decision == "approve" and has_hard and not override_reason:
            raise HTTPException(status_code=422, detail="Failing hard rule requires override_reason")

        if body.decision == "approve" and override_reason and has_hard:
            await write_audit_event(
                conn,
                tenant_id=ctx.tenant_id,
                actor_type="user",
                actor_id=ctx.user_id,
                action="rule.overridden",
                document_id=str(task["document_id"]),
                payload={
                    "task_id": tid,
                    "override_reason": override_reason,
                    "rules": [i["rule_id"] for i in issues_json if i.get("severity") == "hard"],
                },
                dedup_key=f"override:{tid}",
            )

        if body.decision == "approve" and ext is not None and body.corrections:
            sup_tax = data_copy.get("supplier_tax_id")
            sup_name = data_copy.get("supplier_name") or ""
            if sup_tax:
                await record_approved_corrections(
                    conn,
                    tenant_id=ctx.tenant_id,
                    supplier_tax_id=str(sup_tax),
                    supplier_name=str(sup_name),
                    corrections=[
                        {
                            "field_path": c.field_path,
                            "old_value": _get_path(ext["data"] or {}, c.field_path),
                            "new_value": c.new_value,
                            "reason_code": c.reason_code,
                        }
                        for c in body.corrections
                    ],
                    schema_version=ext["schema_version"],
                    approved_by=ctx.user_id,
                    document_id=str(task["document_id"]),
                )

        await conn.execute(
            """UPDATE review_tasks
               SET status = 'resolved',
                   decision = %s,
                   override_reason = %s,
                   resolved_by = %s,
                   active_seconds = %s,
                   extraction_id = COALESCE(%s, extraction_id),
                   version = version + 1,
                   resolved_at = now()
               WHERE id = %s""",
            (
                body.decision,
                override_reason,
                ctx.user_id,
                body.active_seconds,
                reviewed_ext_id,
                tid,
            ),
        )
        await conn.execute(
            """INSERT INTO jobs (tenant_id, document_id, run_no, kind, payload, dedup_key)
               VALUES (%s, %s, %s, 'resume', jsonb_build_object('task_id', %s::text), %s)
               ON CONFLICT (dedup_key) DO NOTHING""",
            (ctx.tenant_id, task["document_id"], task["run_no"], tid, f"resume:{tid}"),
        )

    return DecisionResponse(
        task_id=tid,
        document_id=str(task["document_id"]),
        status="resolved",
        decision=body.decision,
        version=task["version"] + 1,
        extraction_id=reviewed_ext_id,
        issues=issues_json,
    )


class BulkDecisionRequest(BaseModel):
    task_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=100)
    decision: Literal["approve", "reject"]
    reason_code: RejectReasonCode | None = None


class BulkDecisionItemResult(BaseModel):
    task_id: str
    document_id: str | None = None
    ok: bool
    status: str | None = None
    decision: str | None = None
    error: str | None = None


class BulkDecisionResponse(BaseModel):
    results: list[BulkDecisionItemResult]
    succeeded: int
    failed: int


@bulk_review_router.post("/bulk-decision", response_model=BulkDecisionResponse)
async def submit_bulk_decision(
    body: BulkDecisionRequest,
    ctx: TenantContext = Depends(require_role("reviewer")),
    settings: Settings = Depends(get_settings),
    pool=Depends(get_pool),
) -> BulkDecisionResponse:
    if body.decision == "reject" and body.reason_code is None:
        raise HTTPException(status_code=422, detail="reason_code is required for reject")
    if body.decision == "approve" and not settings.bulk_approve_enabled:
        raise HTTPException(
            status_code=403,
            detail="Bulk approve is disabled (BULK_APPROVE_ENABLED=false)",
        )

    seen: set[str] = set()
    ordered_ids: list[str] = []
    for tid_uuid in body.task_ids:
        tid = str(tid_uuid)
        if tid not in seen:
            seen.add(tid)
            ordered_ids.append(tid)

    results: list[BulkDecisionItemResult] = []
    succeeded = 0
    failed = 0

    for tid in ordered_ids:
        async with tenant_tx(pool, ctx.tenant_id) as conn:
            task = await (
                await conn.execute(
                    """SELECT id, document_id, run_no, level, status, assigned_to
                       FROM review_tasks WHERE id = %s FOR UPDATE""",
                    (tid,),
                )
            ).fetchone()
            if task is None:
                failed += 1
                results.append(
                    BulkDecisionItemResult(task_id=tid, ok=False, error="Review task not found")
                )
                continue

            doc_id = str(task["document_id"])
            if task["status"] == "resolved":
                failed += 1
                results.append(
                    BulkDecisionItemResult(
                        task_id=tid, document_id=doc_id, ok=False, error="Task already resolved"
                    )
                )
                continue
            if (
                task["status"] == "claimed"
                and task["assigned_to"] is not None
                and str(task["assigned_to"]) != ctx.user_id
            ):
                failed += 1
                results.append(
                    BulkDecisionItemResult(
                        task_id=tid,
                        document_id=doc_id,
                        ok=False,
                        error="Task is claimed by another reviewer",
                    )
                )
                continue

            doc = await (
                await conn.execute(
                    "SELECT id, status, doc_type, jurisdiction FROM documents WHERE id = %s FOR UPDATE",
                    (doc_id,),
                )
            ).fetchone()
            if doc is None or doc["status"] != "NEEDS_REVIEW":
                failed += 1
                results.append(
                    BulkDecisionItemResult(
                        task_id=tid,
                        document_id=doc_id,
                        ok=False,
                        error=f"Document is {doc['status'] if doc else 'missing'}, not NEEDS_REVIEW",
                    )
                )
                continue

            if body.decision == "approve":
                if task["level"] == 2 and ROLE_ORDER.get(ctx.role, 0) < ROLE_ORDER["approver"]:
                    failed += 1
                    results.append(
                        BulkDecisionItemResult(
                            task_id=tid,
                            document_id=doc_id,
                            ok=False,
                            error="Level 2 task requires approver role",
                        )
                    )
                    continue
                ext = await (
                    await conn.execute(
                        """SELECT data, signals, issues
                           FROM extractions
                           WHERE document_id = %s AND run_no = %s
                           ORDER BY CASE stage WHEN 'reviewed' THEN 3 WHEN 'escalated' THEN 2 ELSE 1 END DESC,
                                    revision DESC
                           LIMIT 1""",
                        (doc_id, task["run_no"]),
                    )
                ).fetchone()
                assessment = assess_batch_row(
                    status=doc["status"],
                    doc_type=doc["doc_type"],
                    jurisdiction=doc.get("jurisdiction") or "GENERIC",
                    data=ext["data"] if ext else None,
                    signals=ext["signals"] if ext else None,
                    issues=ext["issues"] if ext else None,
                )
                if not assessment["is_clean"]:
                    failed += 1
                    results.append(
                        BulkDecisionItemResult(
                            task_id=tid,
                            document_id=doc_id,
                            ok=False,
                            error=assessment["refusal_reason"],
                        )
                    )
                    continue

            await conn.execute(
                """UPDATE review_tasks
                   SET status = 'resolved',
                       decision = %s,
                       override_reason = %s,
                       resolved_by = %s,
                       version = version + 1,
                       resolved_at = now()
                   WHERE id = %s""",
                (
                    body.decision,
                    body.reason_code if body.decision == "reject" else None,
                    ctx.user_id,
                    tid,
                ),
            )
            await conn.execute(
                """INSERT INTO jobs (tenant_id, document_id, run_no, kind, payload, dedup_key)
                   VALUES (%s, %s, %s, 'resume', jsonb_build_object('task_id', %s::text), %s)
                   ON CONFLICT (dedup_key) DO NOTHING""",
                (ctx.tenant_id, doc_id, task["run_no"], tid, f"resume:{tid}"),
            )
            audit_payload: dict[str, Any] = {"bulk": True, "task_id": tid}
            if body.reason_code is not None:
                audit_payload["reason_code"] = body.reason_code
            await write_audit_event(
                conn,
                tenant_id=ctx.tenant_id,
                actor_type="user",
                actor_id=ctx.user_id,
                action="document.approved" if body.decision == "approve" else "document.rejected",
                document_id=doc_id,
                payload=audit_payload,
                dedup_key=f"bulk-{body.decision}:{tid}",
            )
            succeeded += 1
            results.append(
                BulkDecisionItemResult(
                    task_id=tid,
                    document_id=doc_id,
                    ok=True,
                    status="resolved",
                    decision=body.decision,
                )
            )

    return BulkDecisionResponse(results=results, succeeded=succeeded, failed=failed)
