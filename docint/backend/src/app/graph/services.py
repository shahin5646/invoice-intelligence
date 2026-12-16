"""Real graph service implementations backed by Postgres, ObjectStorage, Reading, Extraction, and Rules."""
import asyncio
import json
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.audit import write_audit_event
from app.bank_statements import BankStatement, check_v18_bank_statement
from app.contracts.graph import build_contract_graph
from app.contracts.search import HashedNgramEmbedder, index_contract_clauses
from app.extraction.egress import (
    RemoteEgressBlockedError,
    check_remote_egress_allowed,
    llm_endpoint_host,
)
from app.extraction.evidence import check_extraction_evidence
from app.extraction.extract import extract_raw
from app.extraction.normalize import Invoice, normalize_invoice
from app.extraction.schema_llm import InvoiceRaw
from app.observability import emit_trace_event
from app.prompts.loader import DEFAULT_INVOICE_PROMPT, build_extraction_messages
from app.reading.preprocess import ReadingLimits
from app.reading.sandbox import SandboxLimits, check_file_limits_sandboxed, prepare_document_sandboxed
from app.reading.types import OcrDoc, OcrLine
from app.rules.core import business_key_for
from app.rules.packs import detect_jurisdiction
from app.rules.packs.bd_vat import BDVatPack
from app.rules.packs.generic import GenericPack
from app.rules.registry import Issue, RuleContext, verdict_from_issues
from app.rules.runner import validate_invoice
from app.storage import ObjectStorage
from app.vendor_memory import fetch_vendor_memory, load_vendor_master_for_validation

INVOICE_KEYWORDS = ("invoice", "mushak", "tax invoice", "bill", "receipt", "grand total")
BANK_STATEMENT_KEYWORDS = ("opening balance", "closing balance", "bank statement", "account statement")
CONTRACT_KEYWORDS = ("governing law", "indemnif", "whereas", "confidentiality", "limitation of liability")
SCHEMA_VERSION = "inv-1.0"


def _pack_for(code: str):
    return BDVatPack() if code == "BD-VAT" else GenericPack()


def _ocr_to_json(ocr: OcrDoc) -> bytes:
    payload = {
        "page_count": ocr.page_count,
        "source": ocr.source,
        "lines": [
            {
                "page": ln.page,
                "line_id": ln.line_id,
                "text": ln.text,
                "bbox": list(ln.bbox),
                "conf": ln.conf,
                "source": ln.source,
            }
            for ln in ocr.lines
        ],
    }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _ocr_from_json(raw: bytes) -> OcrDoc:
    data = json.loads(raw.decode("utf-8"))
    lines = [
        OcrLine(
            page=ln["page"],
            line_id=ln["line_id"],
            text=ln["text"],
            bbox=tuple(ln["bbox"]),
            conf=ln["conf"],
            source=ln["source"],
        )
        for ln in data["lines"]
    ]
    return OcrDoc(lines=lines, page_count=data["page_count"], source=data["source"])


class GraphServices:
    """Idempotent services called by LangGraph nodes."""

    def __init__(
        self,
        pool: AsyncConnectionPool,
        storage: ObjectStorage,
        model=None,
        *,
        model_name: str = "unset",
        prompt_version: str = DEFAULT_INVOICE_PROMPT,
        reading_limits: ReadingLimits | None = None,
        sandbox_limits: SandboxLimits | None = None,
        default_sink: str = "tally",
        escalation_model=None,
        fast_model=None,
        ocr_mode: str = "auto",
        remote_llm_egress: bool = False,
        allow_remote_llm_on_real_data: bool = False,
        llm_host: str | None = None,
        read_timeout_s: float = 240.0,
    ) -> None:
        self.pool = pool
        self.storage = storage
        self.model = model
        self.escalation_model = escalation_model
        self.fast_model = fast_model
        self.ocr_mode = ocr_mode
        self.model_name = model_name
        self.prompt_version = prompt_version
        self.reading_limits = reading_limits or ReadingLimits()
        self.sandbox_limits = sandbox_limits or SandboxLimits()
        self.default_sink = default_sink
        self.remote_llm_egress = remote_llm_egress
        self.allow_remote_llm_on_real_data = allow_remote_llm_on_real_data
        self.llm_host = llm_host or llm_endpoint_host()
        self.read_timeout_s = float(read_timeout_s)
        self._ocr_sem = asyncio.Semaphore(1)
        self._file_cache: dict[tuple[str, int], bytes] = {}
        self._task_tenants: dict[str, str] = {}

    def _cache_file_bytes(self, cache_key: tuple[str, int], data: bytes) -> None:
        cache = getattr(self, "_file_cache", None)
        if cache is None:
            cache = {}
            self._file_cache = cache
        cache.pop(cache_key, None)
        cache[cache_key] = data
        while len(cache) > 8:
            oldest = next(iter(cache))
            cache.pop(oldest, None)

    @asynccontextmanager
    async def _tenant_tx(self, tenant_id: str):
        async with self.pool.connection() as conn:
            async with conn.transaction():
                conn.row_factory = dict_row
                await conn.execute("SET LOCAL ROLE docint_worker")
                await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
                yield conn

    def _suffix(self, file_key: str) -> str:
        suf = Path(file_key).suffix.lower()
        return suf if suf in {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"} else ".pdf"

    async def preprocess(self, s: dict) -> dict:
        t0 = time.monotonic()
        cache_key = (s["file_key"], int(s["run_no"]))
        data = await asyncio.to_thread(self.storage.get_bytes, s["file_key"])
        with tempfile.NamedTemporaryFile(suffix=self._suffix(s["file_key"]), delete=False) as tf:
            tf.write(data)
            tmp_path = Path(tf.name)
        try:
            await check_file_limits_sandboxed(tmp_path, self.reading_limits, self.sandbox_limits)
        except BaseException:
            if hasattr(self, "_file_cache"):
                self._file_cache.pop(cache_key, None)
            raise
        finally:
            tmp_path.unlink(missing_ok=True)
        self._cache_file_bytes(cache_key, data)
        emit_trace_event(
            tenant_id=s["tenant_id"],
            doc_id=s["doc_id"],
            run_no=s["run_no"],
            node="preprocess",
            latency_ms=(time.monotonic() - t0) * 1000,
        )
        return {}

    async def _upload_preview_blobs(self, blobs: list[tuple[str, bytes]]) -> None:
        if not blobs:
            return
        await asyncio.gather(
            *(asyncio.to_thread(self.storage.put_bytes, key, raw, "image/png") for key, raw in blobs)
        )

    async def read(self, s: dict) -> dict:
        t0 = time.monotonic()
        cache_key = (s["file_key"], int(s["run_no"]))
        cache = getattr(self, "_file_cache", None)
        data = cache.pop(cache_key, None) if cache is not None else None
        if data is None:
            data = await asyncio.to_thread(self.storage.get_bytes, s["file_key"])
        with tempfile.NamedTemporaryFile(suffix=self._suffix(s["file_key"]), delete=False) as tf:
            tf.write(data)
            tmp_path = Path(tf.name)
        ocr_disabled_scan = False
        qr_payload: dict | None = None
        preview_task: asyncio.Task[None] | None = None
        try:
            with tempfile.TemporaryDirectory(prefix="docint_prep_") as work_dir:
                prepared = await prepare_document_sandboxed(
                    tmp_path,
                    Path(work_dir),
                    self.reading_limits,
                    self.sandbox_limits,
                    ocr_mode=self.ocr_mode,
                )
                qr_payload = prepared.qr_payload
                preview_blobs = [
                    (f"{s['tenant_id']}/{s['doc_id']}/pages/p{idx}.png", p_path.read_bytes())
                    for idx, p_path in enumerate(prepared.preview_paths, start=1)
                ]
                preview_task = asyncio.create_task(self._upload_preview_blobs(preview_blobs))
                if prepared.ocr is not None:
                    ocr = prepared.ocr
                    ocr_disabled_scan = prepared.ocr_disabled_scan
                else:
                    from app.reading.ocr import read_prepared_images

                    sem = getattr(self, "_ocr_sem", None)
                    if sem is None:
                        sem = asyncio.Semaphore(1)
                        self._ocr_sem = sem
                    timeout_s = float(getattr(self, "read_timeout_s", 240.0))
                    async with sem:
                        ocr = await asyncio.wait_for(
                            asyncio.to_thread(
                                read_prepared_images,
                                list(prepared.ocr_paths),
                                self.reading_limits,
                                lang=self.reading_limits.ocr_lang,
                            ),
                            timeout=timeout_s,
                        )
            await preview_task
        except BaseException:
            if preview_task is not None and not preview_task.done():
                preview_task.cancel()
                await asyncio.gather(preview_task, return_exceptions=True)
            raise
        finally:
            tmp_path.unlink(missing_ok=True)
        ocr_key = f"{s['tenant_id']}/{s['doc_id']}/{s['run_no']}/ocr.json"
        await asyncio.to_thread(self.storage.put_bytes, ocr_key, _ocr_to_json(ocr), "application/json")
        out: dict[str, Any] = {"ocr_key": ocr_key}
        if ocr_disabled_scan:
            out["ocr_disabled_scan"] = True
        if qr_payload is not None:
            qr_key = f"{s['tenant_id']}/{s['doc_id']}/{s['run_no']}/qr.json"
            qr_bytes = json.dumps(qr_payload, ensure_ascii=False).encode("utf-8")
            await asyncio.to_thread(self.storage.put_bytes, qr_key, qr_bytes, "application/json")
            out["qr_key"] = qr_key
        emit_trace_event(
            tenant_id=s["tenant_id"],
            doc_id=s["doc_id"],
            run_no=s["run_no"],
            node="read",
            latency_ms=(time.monotonic() - t0) * 1000,
            extra={"count": len(ocr.lines)},
        )
        return out

    async def classify(self, s: dict) -> dict:
        t0 = time.monotonic()
        ocr = _ocr_from_json(self.storage.get_bytes(s["ocr_key"]))
        forced_doc_type = s.get("forced_doc_type")
        if forced_doc_type:
            doc_type = forced_doc_type
        else:
            text = " ".join(ln.text for ln in ocr.lines).casefold()
            if any(kw in text for kw in BANK_STATEMENT_KEYWORDS):
                doc_type = "bank_statement"
            elif any(kw in text for kw in CONTRACT_KEYWORDS):
                doc_type = "contract"
            elif any(kw in text for kw in INVOICE_KEYWORDS):
                doc_type = "invoice"
            else:
                doc_type = "non_invoice"
        jurisdiction = detect_jurisdiction(ocr).code if doc_type == "invoice" else "GENERIC"
        async with self._tenant_tx(s["tenant_id"]) as conn:
            await conn.execute(
                "UPDATE documents SET doc_type = %s, jurisdiction = %s WHERE id = %s",
                (doc_type, jurisdiction, s["doc_id"]),
            )
        emit_trace_event(
            tenant_id=s["tenant_id"],
            doc_id=s["doc_id"],
            run_no=s["run_no"],
            node="classify",
            latency_ms=(time.monotonic() - t0) * 1000,
            extra={"stage": doc_type},
        )
        return {"doc_type": doc_type, "jurisdiction": jurisdiction}

    async def _run_extraction(self, s: dict, stage: str) -> dict:
        t0 = time.monotonic()
        if stage == "escalated" and self.escalation_model:
            active_model = self.escalation_model
        else:
            active_model = self.model
        if active_model is None and self.fast_model is None:
            raise RuntimeError("GraphServices.model is not configured")
        ocr = _ocr_from_json(self.storage.get_bytes(s["ocr_key"]))
        numbered = ocr.to_numbered_text()

        async with self._tenant_tx(s["tenant_id"]) as conn:
            t_row = await (
                await conn.execute("SELECT config FROM tenants WHERE id = %s", (s["tenant_id"],))
            ).fetchone()
            t_cfg = (t_row["config"] or {}) if t_row else {}
            vendor_hints = await fetch_vendor_memory(
                conn,
                ocr_text=numbered,
                schema_version=SCHEMA_VERSION,
                tenant_tax_id=t_cfg.get("tax_id"),
                memory_enabled=bool(t_cfg.get("memory_enabled", True)),
            )

        if stage == "model" and vendor_hints and self.fast_model is not None:
            active_model = self.fast_model
        if active_model is None:
            raise RuntimeError("GraphServices.model is not configured")

        msgs = build_extraction_messages(
            numbered, version=self.prompt_version, vendor_hints=vendor_hints
        )
        is_non_synthetic_remote = False
        if self.remote_llm_egress:
            try:
                doc_bytes = self.storage.get_bytes(s["file_key"]) if s.get("file_key") else b""
            except Exception as exc:
                if not self.allow_remote_llm_on_real_data:
                    raise RemoteEgressBlockedError("remote model not approved for real data (Q4)") from exc
                doc_bytes = b""
            is_non_synthetic_remote = check_remote_egress_allowed(
                doc_bytes,
                remote_llm_egress=True,
                allow_remote_llm_on_real_data=self.allow_remote_llm_on_real_data,
            )
        if is_non_synthetic_remote:
            async with self._tenant_tx(s["tenant_id"]) as conn:
                await write_audit_event(
                    conn,
                    tenant_id=s["tenant_id"],
                    actor_type="system",
                    actor_id="worker",
                    action="egress.real_data_sent",
                    document_id=s["doc_id"],
                    payload={
                        "endpoint_host": self.llm_host,
                        "document_id": s["doc_id"],
                        "stage": stage,
                    },
                    dedup_key=f"egress:{s['doc_id']}:{s['run_no']}:{stage}",
                )
        doc_type = s.get("doc_type", "invoice")
        contract_clauses_to_index: list[dict] = []
        if doc_type == "contract":
            pages_map: dict[int, list[str]] = {}
            for ln in ocr.lines:
                pages_map.setdefault(ln.page, []).append(ln.text)
            pages = [{"page": p, "text": "\n".join(lines)} for p, lines in sorted(pages_map.items())]
            contract_res = await build_contract_graph().ainvoke(
                {
                    "doc_id": s["doc_id"],
                    "tenant_id": s["tenant_id"],
                    "pages": pages,
                    "extracted_terms": [],
                }
            )
            data_json = contract_res.get("report", {})
            signals_json = {"doc_type": "contract"}
            contract_clauses_to_index = list(contract_res.get("verified_terms") or [])
        elif doc_type == "bank_statement":
            stmt_model = active_model.with_structured_output(BankStatement)
            stmt_raw = await stmt_model.ainvoke(msgs)
            if isinstance(stmt_raw, BankStatement):
                data_json = stmt_raw.model_dump(mode="json")
                signals_json = {"doc_type": "bank_statement"}
            else:
                data_json = BankStatement(opening_balance=0, closing_balance=0).model_dump(mode="json")
                signals_json = {"doc_type": "bank_statement", "format_failed": True}
        else:
            raw: InvoiceRaw | None = await extract_raw(active_model, msgs)
            jurisdiction = s.get("jurisdiction", "GENERIC")

            if raw is None:
                data_json = Invoice().model_dump(mode="json")
                signals_json = {"format_failed": True}
            else:
                from app.extraction.fake_demo import FakeDemoChatModel

                ev = check_extraction_evidence(raw, ocr)
                norm = normalize_invoice(raw, jurisdiction=jurisdiction)
                data_json = norm.invoice.model_dump(mode="json")
                is_demo_fake = isinstance(active_model, FakeDemoChatModel)
                fields_sig: dict[str, Any] = {}
                for p, fe in ev.items():
                    if fe.value is not None or fe.flags:
                        entry: dict[str, Any] = {
                            "value": fe.value,
                            "boxes": fe.boxes,
                            "flags": list(fe.flags),
                        }
                        if is_demo_fake:
                            # DEMO DATA ONLY: fixed synthetic confidence for demo mode;
                            # real models have no confidence yet.
                            entry["confidence"] = 0.95
                        fields_sig[p] = entry
                signals_json = {
                    "norm_flags": norm.flags,
                    "fields": fields_sig,
                    **({"demo_data": True} if is_demo_fake else {}),
                }

        ext_id = uuid.uuid4()
        async with self._tenant_tx(s["tenant_id"]) as conn:
            row = await (
                await conn.execute(
                    """INSERT INTO extractions
                       (id, tenant_id, document_id, run_no, stage, revision,
                        schema_version, prompt_version, model, data, signals, issues)
                       VALUES (%s, %s, %s, %s, %s, 0, %s, %s, %s, %s::jsonb, %s::jsonb, '[]'::jsonb)
                       ON CONFLICT (document_id, run_no, stage, revision)
                       DO UPDATE SET data = EXCLUDED.data, signals = EXCLUDED.signals,
                                     model = EXCLUDED.model, prompt_version = EXCLUDED.prompt_version
                       RETURNING id""",
                    (
                        ext_id,
                        s["tenant_id"],
                        s["doc_id"],
                        s["run_no"],
                        stage,
                        SCHEMA_VERSION,
                        self.prompt_version,
                        self.model_name,
                        json.dumps(data_json),
                        json.dumps(signals_json),
                    ),
                )
            ).fetchone()
            saved_id = str(row["id"])
            if contract_clauses_to_index:
                await index_contract_clauses(
                    conn,
                    tenant_id=s["tenant_id"],
                    document_id=s["doc_id"],
                    clauses=contract_clauses_to_index,
                    embedder=HashedNgramEmbedder(),
                )
            await write_audit_event(
                conn,
                tenant_id=s["tenant_id"],
                actor_type="model",
                actor_id=self.model_name,
                action="extraction.created",
                document_id=s["doc_id"],
                payload={
                    "extraction_id": saved_id,
                    "stage": stage,
                    "model": self.model_name,
                    "prompt_version": self.prompt_version,
                    "schema_version": SCHEMA_VERSION,
                },
                dedup_key=f"extract:{s['doc_id']}:{s['run_no']}:{stage}",
            )
        emit_trace_event(
            tenant_id=s["tenant_id"],
            doc_id=s["doc_id"],
            run_no=s["run_no"],
            node="extract",
            latency_ms=(time.monotonic() - t0) * 1000,
            extra={
                "stage": stage,
                "model": self.model_name,
                "prompt_version": self.prompt_version,
                "schema_version": SCHEMA_VERSION,
            },
        )
        return {"extraction_id": saved_id}

    async def extract(self, s: dict) -> dict:
        return await self._run_extraction(s, stage="model")

    async def escalate_read(self, s: dict) -> dict:
        return await self._run_extraction(s, stage="escalated")

    async def validate(self, s: dict) -> dict:
        t0 = time.monotonic()
        ocr_text = ""
        if s.get("ocr_key"):
            ocr = _ocr_from_json(self.storage.get_bytes(s["ocr_key"]))
            ocr_text = ocr.to_numbered_text()
        qr_payload: dict | None = None
        if s.get("qr_key"):
            try:
                qr_payload = json.loads(self.storage.get_bytes(s["qr_key"]).decode("utf-8"))
            except Exception:
                qr_payload = None

        async with self._tenant_tx(s["tenant_id"]) as conn:
            conn.row_factory = dict_row
            ext = await (
                await conn.execute(
                    "SELECT id, data, signals FROM extractions WHERE id = %s",
                    (s["extraction_id"],),
                )
            ).fetchone()
            doc_type = s.get("doc_type", "invoice")
            if doc_type == "contract":
                findings = (ext["data"] or {}).get("risk_findings", [])
                issues = [
                    Issue(
                        rule_id=str(f.get("rule_id", "R00")),
                        severity=str(f.get("severity", "soft")),  # type: ignore[arg-type]
                        fields=(str(f.get("clause_id", "clause")),),
                        message=str(f.get("message", "Contract risk finding")),
                    )
                    for f in findings
                ]
            elif doc_type == "bank_statement":
                stmt = BankStatement.model_validate(ext["data"])
                issues = check_v18_bank_statement(stmt)
            else:
                inv = Invoice.model_validate(ext["data"])
                signals = ext["signals"] or {}
                ev_flags = {
                    p: tuple(info.get("flags", ()))
                    for p, info in signals.get("fields", {}).items()
                }
                jurisdiction = s.get("jurisdiction", "GENERIC")
                key_rows = await (
                    await conn.execute(
                        """SELECT jurisdiction, supplier_key, invoice_no, fiscal_year
                           FROM invoice_keys WHERE document_id <> %s""",
                        (s["doc_id"],),
                    )
                ).fetchall()
                existing_keys = frozenset(
                    (r["jurisdiction"], r["supplier_key"], r["invoice_no"], r["fiscal_year"])
                    for r in key_rows
                )
                vm_tax, vm_name, vm_aliases = await load_vendor_master_for_validation(
                    conn, supplier_tax_id=inv.supplier_tax_id
                )
                ctx = RuleContext(
                    jurisdiction=jurisdiction,
                    existing_business_keys=existing_keys,
                    evidence_flags=ev_flags,
                    norm_flags=signals.get("norm_flags", {}),
                    ocr_text=ocr_text,
                    qr_payload=qr_payload,
                    vendor_master_tax_id=vm_tax,
                    vendor_master_name=vm_name,
                    vendor_master_aliases=vm_aliases,
                )
                issues = validate_invoice(inv, ctx, _pack_for(jurisdiction))
            issues_json = [
                {
                    "rule_id": i.rule_id,
                    "severity": i.severity,
                    "fields": list(i.fields),
                    "message": i.message,
                }
                for i in issues
            ]
            await conn.execute(
                "UPDATE extractions SET issues = %s::jsonb WHERE id = %s",
                (json.dumps(issues_json), s["extraction_id"]),
            )
        emit_trace_event(
            tenant_id=s["tenant_id"],
            doc_id=s["doc_id"],
            run_no=s["run_no"],
            node="validate",
            latency_ms=(time.monotonic() - t0) * 1000,
            extra={"count": len(issues)},
        )
        return {"verdict": verdict_from_issues(issues)}

    async def create_review_task(self, s: dict, round_: int, level: int) -> str:
        flagged = s.get("verdict", {}).get("flags", [])
        if s.get("ocr_disabled_scan"):
            flagged = [
                {
                    "rule_id": "NO_DATA",
                    "severity": "hard",
                    "fields": [],
                    "message": "no data extracted",
                }
            ]
        task_id = uuid.uuid4()
        async with self._tenant_tx(s["tenant_id"]) as conn:
            if s.get("ocr_disabled_scan"):
                await conn.execute(
                    """UPDATE documents
                       SET status = 'NEEDS_REVIEW',
                           doc_type = 'non_invoice',
                           failure_reason = 'scanned document; OCR is off in demo mode'
                       WHERE id = %s""",
                    (s["doc_id"],),
                )
            else:
                await conn.execute(
                    "UPDATE documents SET status = 'NEEDS_REVIEW' WHERE id = %s", (s["doc_id"],)
                )
            row = await (
                await conn.execute(
                    """INSERT INTO review_tasks
                       (id, tenant_id, document_id, run_no, round, level, extraction_id, flagged)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                       ON CONFLICT (document_id, run_no, round)
                       DO UPDATE SET level = EXCLUDED.level,
                                     extraction_id = EXCLUDED.extraction_id,
                                     flagged = EXCLUDED.flagged
                       RETURNING id""",
                    (
                        task_id,
                        s["tenant_id"],
                        s["doc_id"],
                        s["run_no"],
                        round_,
                        level,
                        s.get("extraction_id"),
                        json.dumps(flagged),
                    ),
                )
            ).fetchone()
        saved_task_id = str(row["id"])
        self._task_tenants[saved_task_id] = str(s["tenant_id"])
        return saved_task_id

    async def load_outcome(self, task_id: str) -> dict:
        async with self.pool.connection() as conn:
            async with conn.transaction():
                conn.row_factory = dict_row
                await conn.execute("SET LOCAL ROLE docint_worker")
                tenant_id = self._task_tenants.get(task_id)
                if tenant_id is None:
                    job_row = await (
                        await conn.execute(
                            "SELECT tenant_id FROM jobs WHERE payload->>'task_id' = %s LIMIT 1",
                            (task_id,),
                        )
                    ).fetchone()
                    if job_row is None:
                        raise RuntimeError(f"Cannot resolve tenant_id for review task {task_id}")
                    tenant_id = str(job_row["tenant_id"])

                await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
                task = await (
                    await conn.execute(
                        "SELECT tenant_id, document_id, run_no, decision, override_reason "
                        "FROM review_tasks WHERE id = %s",
                        (task_id,),
                    )
                ).fetchone()
                ext = await (
                    await conn.execute(
                        """SELECT issues FROM extractions
                           WHERE document_id = %s AND run_no = %s
                           ORDER BY CASE stage WHEN 'reviewed' THEN 3 WHEN 'escalated' THEN 2 ELSE 1 END DESC,
                                    revision DESC
                           LIMIT 1""",
                        (task["document_id"], task["run_no"]),
                    )
                ).fetchone()
                issues = (ext["issues"] if ext else None) or []
                has_hard = any(i.get("severity") == "hard" for i in issues)
                has_dup = any(i.get("rule_id") == "V14" for i in issues)
                unresolved_hard = has_hard and not bool(task["override_reason"])
                return {
                    "decision": task["decision"] or "approve",
                    "unresolved_hard": unresolved_hard,
                    "needs_approver": has_dup,
                }

    async def finalize(self, s: dict) -> bool:
        t0 = time.monotonic()
        async with self._tenant_tx(s["tenant_id"]) as conn:
            conn.row_factory = dict_row
            ext = await (
                await conn.execute(
                    """SELECT id, data FROM extractions
                       WHERE document_id = %s AND run_no = %s
                       ORDER BY CASE stage WHEN 'reviewed' THEN 3 WHEN 'escalated' THEN 2 ELSE 1 END DESC,
                                revision DESC
                       LIMIT 1""",
                    (s["doc_id"], s["run_no"]),
                )
            ).fetchone()
            doc_type = s.get("doc_type", "invoice")
            is_invoice = doc_type in (None, "invoice")
            if ext is not None and is_invoice:
                inv = Invoice.model_validate(ext["data"])
                jurisdiction = s.get("jurisdiction", "GENERIC")
                bkey = business_key_for(inv, jurisdiction)
                if bkey is not None:
                    existing_for_doc = await (
                        await conn.execute(
                            "SELECT 1 FROM invoice_keys WHERE document_id = %s", (s["doc_id"],)
                        )
                    ).fetchone()
                    if existing_for_doc is None:
                        dup_seq = 0
                        if s.get("level", 1) >= 2:
                            max_row = await (
                                await conn.execute(
                                    """SELECT COALESCE(MAX(dup_seq), -1) + 1 AS next_seq
                                       FROM invoice_keys
                                       WHERE tenant_id = %s AND jurisdiction = %s
                                         AND supplier_key = %s AND series_scope = ''
                                         AND invoice_no = %s AND fiscal_year = %s""",
                                    (s["tenant_id"], *bkey),
                                )
                            ).fetchone()
                            dup_seq = int(max_row["next_seq"])
                        inserted = await (
                            await conn.execute(
                                """INSERT INTO invoice_keys
                                   (tenant_id, jurisdiction, supplier_key, series_scope,
                                    invoice_no, fiscal_year, dup_seq, document_id)
                                   VALUES (%s, %s, %s, '', %s, %s, %s, %s)
                                   ON CONFLICT DO NOTHING RETURNING document_id""",
                                (s["tenant_id"], *bkey, dup_seq, s["doc_id"]),
                            )
                        ).fetchone()
                        if inserted is None:
                            return False

            await conn.execute(
                """UPDATE documents
                   SET status = 'APPROVED',
                       sync_status = CASE WHEN %s THEN 'PENDING' ELSE sync_status END
                   WHERE id = %s""",
                (ext is not None and is_invoice, s["doc_id"]),
            )
            if ext is not None and is_invoice:
                ext_id = str(ext["id"])
                idem_key = f"{s['tenant_id']}:{s['doc_id']}:{ext_id}:{self.default_sink}"
                outbox_payload = {
                    "document_id": s["doc_id"],
                    "extraction_id": ext_id,
                    "jurisdiction": s.get("jurisdiction", "GENERIC"),
                    "data": ext["data"],
                }
                await conn.execute(
                    """INSERT INTO outbox (id, tenant_id, document_id, extraction_id, sink,
                                           idempotency_key, payload)
                       VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                       ON CONFLICT (idempotency_key) DO NOTHING""",
                    (
                        str(uuid.uuid4()),
                        s["tenant_id"],
                        s["doc_id"],
                        ext_id,
                        self.default_sink,
                        idem_key,
                        json.dumps(outbox_payload),
                    ),
                )
            await write_audit_event(
                conn,
                tenant_id=s["tenant_id"],
                actor_type="system",
                actor_id="worker",
                action="document.approved",
                document_id=s["doc_id"],
                payload={"run_no": s["run_no"]},
                dedup_key=f"approve:{s['doc_id']}:{s['run_no']}",
            )
            emit_trace_event(
                tenant_id=s["tenant_id"],
                doc_id=s["doc_id"],
                run_no=s["run_no"],
                node="finalize",
                latency_ms=(time.monotonic() - t0) * 1000,
            )
            return True

    async def reject(self, s: dict) -> None:
        async with self._tenant_tx(s["tenant_id"]) as conn:
            await conn.execute(
                "UPDATE documents SET status = 'REJECTED' WHERE id = %s", (s["doc_id"],)
            )
            await write_audit_event(
                conn,
                tenant_id=s["tenant_id"],
                actor_type="system",
                actor_id="worker",
                action="document.rejected",
                document_id=s["doc_id"],
                payload={"run_no": s["run_no"]},
                dedup_key=f"reject:{s['doc_id']}:{s['run_no']}",
            )

    async def quarantine(self, s: dict, node: str, error: str) -> None:
        is_egress = "RemoteEgressBlockedError" in error
        status = "EGRESS_BLOCKED" if is_egress else "QUARANTINED"
        reason = (
            "remote model not approved for real data (Q4)"
            if is_egress
            else f"{node}: {error[:300]}"
        )
        async with self._tenant_tx(s["tenant_id"]) as conn:
            await conn.execute(
                "UPDATE documents SET status = %s, failure_reason = %s WHERE id = %s",
                (status, reason, s["doc_id"]),
            )
            await write_audit_event(
                conn,
                tenant_id=s["tenant_id"],
                actor_type="system",
                actor_id="worker",
                action="document.quarantined",
                document_id=s["doc_id"],
                payload={"node": node, "error": error[:300], "status": status},
                dedup_key=f"quarantine:{s['doc_id']}:{s['run_no']}",
            )
