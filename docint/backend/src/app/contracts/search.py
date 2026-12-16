"""Hybrid contract clause search: tenant-filtered tsvector + pgvector + RRF (M10.2)."""

from __future__ import annotations

import hashlib
import math
import re
import uuid
from collections.abc import Sequence
from typing import Any, Protocol

from psycopg import AsyncConnection

VECTOR_DIMS = 64
_WORD_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)


class Embedder(Protocol):
    name: str
    version: str
    dims: int

    def embed(self, text: str) -> list[float]: ...


class Reranker(Protocol):
    name: str

    def score(self, query: str, passages: Sequence[str]) -> list[float]: ...


class LexicalReranker:
    """Lexical pairwise overlap reranker over top hybrid candidates (no neural cross-encoder)."""

    name = "lexical-overlap-v1"

    @staticmethod
    def _tokens(text: str) -> list[str]:
        return _WORD_RE.findall(text.lower())

    def score(self, query: str, passages: Sequence[str]) -> list[float]:
        q_toks = self._tokens(query)
        q_set = set(q_toks)
        q_bigrams = set(zip(q_toks, q_toks[1:], strict=False))
        q_nums = {t for t in q_toks if any(ch.isdigit() for ch in t)}
        q_clean = " ".join(q_toks)

        scores: list[float] = []
        for passage in passages:
            p_toks = self._tokens(passage)
            p_set = set(p_toks)
            p_bigrams = set(zip(p_toks, p_toks[1:], strict=False))
            p_clean = " ".join(p_toks)

            cov = len(q_set & p_set) / max(1, len(q_set))
            bi_cov = len(q_bigrams & p_bigrams) / max(1, len(q_bigrams)) if q_bigrams else 0.0
            num_cov = len(q_nums & p_set) / max(1, len(q_nums)) if q_nums else cov
            phrase_bonus = 1.0 if q_clean and q_clean in p_clean else 0.0

            # Tight span bonus: smaller window containing matched query terms scores higher
            positions = [idx for idx, t in enumerate(p_toks) if t in q_set]
            span = (positions[-1] - positions[0] + 1) if len(positions) >= 2 else len(p_toks) + 1
            density = len(positions) / max(1, span)

            pair_score = (
                0.40 * cov
                + 0.25 * bi_cov
                + 0.20 * num_cov
                + 0.10 * density
                + 0.05 * phrase_bonus
            )
            scores.append(round(pair_score, 6))
        return scores


def rerank_clauses(
    query: str,
    candidates: Sequence[dict[str, Any]],
    *,
    reranker: Reranker | None = None,
    top_k: int = 10,
) -> list[dict[str, Any]]:
    """Rerank top hybrid candidates (20-30) with a lexical reranker and return top_k."""
    if not candidates:
        return []
    rk = reranker or LexicalReranker()
    passages = [str(c["quote"]) for c in candidates]
    rk_scores = rk.score(query, passages)
    paired = sorted(
        zip(candidates, rk_scores, strict=True),
        key=lambda item: (-item[1], -float(item[0].get("rrf_score", 0.0)), str(item[0]["id"])),
    )
    out: list[dict[str, Any]] = []
    for cand, r_score in paired[:top_k]:
        out.append({**cand, "rerank_score": r_score})
    return out


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        out = [0.0] * len(vec)
        out[0] = 1.0
        return out
    return [v / norm for v in vec]


def _accumulate_hashed(vec: list[float], token: str, weight: float = 1.0) -> None:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    bucket = int.from_bytes(digest[:4], "little") % len(vec)
    sign = 1.0 if (digest[4] & 1) == 0 else -1.0
    vec[bucket] += sign * weight


class HashUnigramEmbedder:
    """Baseline word-unigram hashed embedder (v1)."""

    name = "hash-unigram"
    version = "v1"
    dims = VECTOR_DIMS

    def embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dims
        for tok in _WORD_RE.findall(text.lower()):
            _accumulate_hashed(vec, tok, 1.0)
        return _l2_normalize(vec)


class HashedNgramEmbedder:
    """Word + character 3..5-gram hashed embedder (v2; lexical hashing, no neural model)."""

    name = "char-ngram-3-5"
    version = "v2"
    dims = VECTOR_DIMS

    def embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dims
        clean = " ".join(text.lower().split())
        for tok in _WORD_RE.findall(clean):
            _accumulate_hashed(vec, f"w:{tok}", 2.0)
        padded = f" {clean} "
        for n in (3, 4, 5):
            for i in range(max(0, len(padded) - n + 1)):
                _accumulate_hashed(vec, f"c{n}:{padded[i : i + n]}", 0.5)
        return _l2_normalize(vec)


def format_vector_literal(vec: Sequence[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"


def reciprocal_rank_fusion(
    *ranked_lists: Sequence[str],
    k: int = 60,
) -> list[tuple[str, float]]:
    """Fuse multiple ordered ID lists using Reciprocal Rank Fusion."""
    scores: dict[str, float] = {}
    for ranked in ranked_lists:
        for rank, item_id in enumerate(ranked, start=1):
            scores[item_id] = scores.get(item_id, 0.0) + (1.0 / (k + rank))
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))


async def index_contract_clauses(
    conn: AsyncConnection[Any],
    *,
    tenant_id: str,
    document_id: str,
    clauses: Sequence[dict[str, Any]],
    embedder: Embedder,
) -> int:
    """Index verified contract clauses with tsvector and model-versioned pgvector."""
    count = 0
    for cl in clauses:
        quote = str(cl["quote"])
        vec_lit = format_vector_literal(embedder.embed(quote))
        await conn.execute(
            """INSERT INTO contract_clauses
               (id, tenant_id, document_id, clause_id, category, page,
                char_start, char_end, quote, embedding_model, embedding_version, embedding)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
               ON CONFLICT (tenant_id, document_id, clause_id, embedding_model, embedding_version)
               DO UPDATE SET quote = EXCLUDED.quote,
                             category = EXCLUDED.category,
                             page = EXCLUDED.page,
                             char_start = EXCLUDED.char_start,
                             char_end = EXCLUDED.char_end,
                             embedding = EXCLUDED.embedding""",
            (
                str(uuid.uuid4()),
                tenant_id,
                document_id,
                str(cl["clause_id"]),
                str(cl.get("category", "termination")),
                int(cl["page"]),
                int(cl["char_start"]),
                int(cl["char_end"]),
                quote,
                embedder.name,
                embedder.version,
                vec_lit,
            ),
        )
        count += 1
    return count


async def hybrid_search_clauses(
    conn: AsyncConnection[Any],
    *,
    query: str,
    embedder: Embedder,
    top_k: int = 10,
    candidate_limit: int = 30,
    rrf_k: int = 60,
    reranker: Reranker | None = None,
) -> list[dict[str, Any]]:
    """Run tenant-filtered tsvector + pgvector search and fuse with RRF."""
    kw_rows = await (
        await conn.execute(
            """SELECT id
               FROM contract_clauses
               WHERE content_tsv @@ websearch_to_tsquery('english', %s)
               ORDER BY ts_rank_cd(content_tsv, websearch_to_tsquery('english', %s)) DESC, id ASC
               LIMIT %s""",
            (query, query, candidate_limit),
        )
    ).fetchall()
    kw_ids = [str(r["id"]) for r in kw_rows]

    q_vec = format_vector_literal(embedder.embed(query))
    vec_rows = await (
        await conn.execute(
            """SELECT id
               FROM contract_clauses
               WHERE embedding_model = %s AND embedding_version = %s
               ORDER BY embedding <=> %s::vector ASC, id ASC
               LIMIT %s""",
            (embedder.name, embedder.version, q_vec, candidate_limit),
        )
    ).fetchall()
    vec_ids = [str(r["id"]) for r in vec_rows]

    fetch_k = candidate_limit if reranker is not None else top_k
    fused = reciprocal_rank_fusion(kw_ids, vec_ids, k=rrf_k)[:fetch_k]
    if not fused:
        return []

    score_map = dict(fused)
    ordered_ids = [cid for cid, _ in fused]
    detail_rows = await (
        await conn.execute(
            """SELECT id, document_id, clause_id, category, page, char_start, char_end,
                      quote, embedding_model, embedding_version
               FROM contract_clauses
               WHERE id = ANY(%s::uuid[])""",
            (ordered_ids,),
        )
    ).fetchall()
    by_id = {str(r["id"]): r for r in detail_rows}

    results: list[dict[str, Any]] = []
    for cid in ordered_ids:
        row = by_id.get(cid)
        if row is None:
            continue
        results.append(
            {
                "id": cid,
                "document_id": str(row["document_id"]),
                "clause_id": row["clause_id"],
                "category": row["category"],
                "page": int(row["page"]),
                "char_start": int(row["char_start"]),
                "char_end": int(row["char_end"]),
                "quote": row["quote"],
                "embedding_model": row["embedding_model"],
                "embedding_version": row["embedding_version"],
                "rrf_score": round(score_map[cid], 6),
            }
        )
    if reranker is not None:
        return rerank_clauses(query, results, reranker=reranker, top_k=top_k)
    return results
