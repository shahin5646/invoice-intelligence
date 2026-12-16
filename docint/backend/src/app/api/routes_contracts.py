"""Contract clause search and clause-citation endpoints (P6.3, tenant-isolated via RLS)."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.auth import TenantContext
from app.api.deps import get_pool, require_role, tenant_tx
from app.contracts.search import HashedNgramEmbedder, LexicalReranker, hybrid_search_clauses

router = APIRouter(prefix="/contracts", tags=["contracts"])


class ContractSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    top_k: int = Field(default=10, ge=1, le=50)


@router.post("/search")
async def search_contract_clauses(
    body: ContractSearchRequest,
    ctx: TenantContext = Depends(require_role("uploader")),
    pool=Depends(get_pool),
) -> dict[str, Any]:
    """Run tenant-isolated hybrid (tsvector + pgvector + RRF + lexical rerank) clause search."""
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        results = await hybrid_search_clauses(
            conn,
            query=body.query,
            embedder=HashedNgramEmbedder(),
            top_k=body.top_k,
            reranker=LexicalReranker(),
        )
    return {"query": body.query, "results": results}


@router.get("/{document_id}/clauses")
async def get_contract_clauses(
    document_id: uuid.UUID,
    ctx: TenantContext = Depends(require_role("uploader")),
    pool=Depends(get_pool),
) -> dict[str, Any]:
    """Return indexed clauses and risk findings for a contract document."""
    doc_id = str(document_id)
    async with tenant_tx(pool, ctx.tenant_id) as conn:
        doc = await (
            await conn.execute(
                "SELECT id, status, doc_type, current_run FROM documents WHERE id = %s",
                (doc_id,),
            )
        ).fetchone()
        if doc is None:
            raise HTTPException(status_code=404, detail="Document not found")

        clauses = await (
            await conn.execute(
                """SELECT id, clause_id, category, page, char_start, char_end, quote
                   FROM contract_clauses
                   WHERE document_id = %s
                   ORDER BY page ASC, char_start ASC""",
                (doc_id,),
            )
        ).fetchall()

        ext = await (
            await conn.execute(
                """SELECT data, issues
                   FROM extractions
                   WHERE document_id = %s AND run_no = %s
                   ORDER BY CASE stage WHEN 'reviewed' THEN 3 WHEN 'escalated' THEN 2 ELSE 1 END DESC,
                            revision DESC
                   LIMIT 1""",
                (doc_id, doc["current_run"]),
            )
        ).fetchone()

    return {
        "document_id": doc_id,
        "status": doc["status"],
        "clauses": [
            {
                "id": str(c["id"]),
                "clause_id": c["clause_id"],
                "category": c["category"],
                "page": int(c["page"]),
                "char_start": int(c["char_start"]),
                "char_end": int(c["char_end"]),
                "quote": c["quote"],
            }
            for c in clauses
        ],
        "risk_findings": (ext["issues"] if ext else []) or [],
        "report": (ext["data"] if ext else {}) or {},
    }
