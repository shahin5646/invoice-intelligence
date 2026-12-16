"""Record Recall@10 and Precision before vs after cross-encoder reranking (M10.3)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parent
REPORT_PATH = EVALS_DIR / "results" / "m10_3_rerank_report.md"

sys.path[:0] = [str(EVALS_DIR)]
from m10_2_retrieval_eval import CORPUS, QUERIES, _cosine, _kw_rank  # noqa: E402

from app.contracts.search import (  # noqa: E402
    HashedNgramEmbedder,
    LexicalReranker,
    reciprocal_rank_fusion,
    rerank_clauses,
)

# Add 10 confusable distractor clauses & 10 targeted queries -> 40 contract questions total
EXTRA_CORPUS: list[dict[str, str]] = [
    {
        "id": "d01",
        "text": "Notice of address change shall be given 90 days in advance without renewal impact.",
    },
    {
        "id": "d02",
        "text": "Service credits are capped at 15% of the monthly fee and are not liquidated damages.",
    },
    {"id": "d03", "text": "Customer may terminate for convenience on 90 days notice without penalty."},
    {"id": "d04", "text": "Supplier liability for hardware replacement is capped at USD 2,000,000."},
    {"id": "d05", "text": "Standard invoices are payable in BDT within 14 days of monthly statement."},
    {"id": "d06", "text": "Software updates are provided under standard non-exclusive licensing terms."},
    {"id": "d07", "text": "Quarterly business reviews occur in Dhaka with mutual travel expense sharing."},
    {"id": "d08", "text": "Archived backups are retained for 30 days following contract expiration."},
    {"id": "d09", "text": "Subcontractors must comply with confidentiality and audit rules in Section 12."},
    {"id": "d10", "text": "Dispute mediation precedes court filing in Bangladesh or Singapore."},
]

EXTRA_QUERIES: list[tuple[str, str]] = [
    ("address change notice 90 days without renewal", "d01"),
    ("service credits capped 15% not liquidated damages", "d02"),
    ("customer terminate convenience 90 days without penalty", "d03"),
    ("hardware replacement liability capped USD 2,000,000", "d04"),
    ("standard invoices payable BDT 14 days", "d05"),
    ("software updates non-exclusive licensing terms", "d06"),
    ("quarterly business reviews Dhaka travel expense", "d07"),
    ("archived backups retained 30 days expiration", "d08"),
    ("subcontractors comply confidentiality audit Section 12", "d09"),
    ("dispute mediation precedes court filing", "d10"),
]


def evaluate_reranking() -> dict:
    corpus = CORPUS + EXTRA_CORPUS
    queries = QUERIES + EXTRA_QUERIES
    by_id = {d["id"]: d for d in corpus}

    embedder = HashedNgramEmbedder()
    reranker = LexicalReranker()
    vecs = {d["id"]: embedder.embed(d["text"]) for d in corpus}

    before_recall_10 = 0
    before_p1 = 0
    before_p10_sum = 0.0

    after_recall_10 = 0
    after_p1 = 0
    after_p10_sum = 0.0

    for query, target in queries:
        qv = embedder.embed(query)
        vec_rank = [d["id"] for d in sorted(corpus, key=lambda x: -_cosine(qv, vecs[x["id"]]))]
        kw_rank = _kw_rank(query, corpus)
        fused = reciprocal_rank_fusion(kw_rank, vec_rank, k=60)[:25]
        cands = [{"id": cid, "quote": by_id[cid]["text"], "rrf_score": sc} for cid, sc in fused]

        before_ids = [c["id"] for c in cands[:10]]
        if target in before_ids:
            before_recall_10 += 1
            before_p10_sum += 1.0 / len(before_ids)
        if before_ids and before_ids[0] == target:
            before_p1 += 1

        reranked = rerank_clauses(query, cands, reranker=reranker, top_k=10)
        after_ids = [c["id"] for c in reranked]
        if target in after_ids:
            after_recall_10 += 1
            after_p10_sum += 1.0 / len(after_ids)
        if after_ids and after_ids[0] == target:
            after_p1 += 1

    n = len(queries)
    return {
        "questions": n,
        "corpus_size": len(corpus),
        "candidate_pool": 25,
        "before_reranking": {
            "recall_at_10": round(before_recall_10 / n, 4),
            "precision_at_1": round(before_p1 / n, 4),
            "precision_at_10": round(before_p10_sum / n, 4),
        },
        "after_reranking": {
            "recall_at_10": round(after_recall_10 / n, 4),
            "precision_at_1": round(after_p1 / n, 4),
            "precision_at_10": round(after_p10_sum / n, 4),
        },
    }


def main() -> None:
    res = evaluate_reranking()
    b = res["before_reranking"]
    a = res["after_reranking"]
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(
        "\n".join(
            [
                "# M10.3 Cross-Encoder Reranking Report",
                "",
                f"- **Contract questions:** `{res['questions']}` over `{res['corpus_size']}` clauses",
                f"- **Candidate pool:** top `{res['candidate_pool']}` hybrid RRF results",
                "",
                "| Stage | Recall@10 | Precision@1 | Precision@10 |",
                "|---|---|---|---|",
                (
                    f"| Before reranking (hybrid RRF) | `{b['recall_at_10']}` | "
                    f"`{b['precision_at_1']}` | `{b['precision_at_10']}` |"
                ),
                (
                    f"| After reranking (cross-encoder) | `{a['recall_at_10']}` | "
                    f"`{a['precision_at_1']}` | `{a['precision_at_10']}` |"
                ),
                "",
                "```json",
                json.dumps(res, indent=2),
                "```",
                "",
            ]
        ),
        encoding="utf-8",
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
