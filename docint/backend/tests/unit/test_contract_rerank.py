"""Unit tests for cross-encoder reranking and M10.3 retrieval metrics."""

import sys
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parents[2] / "evals"
sys.path[:0] = [str(EVALS_DIR)]
from m10_3_rerank_eval import evaluate_reranking  # noqa: E402

from app.contracts.search import LexicalReranker, rerank_clauses  # noqa: E402


def test_cross_encoder_rerank_promotes_exact_clause_and_records_metrics():
    cands = [
        {
            "id": "c-noise",
            "quote": "Notice of address change requires 90 days advance letter.",
            "rrf_score": 0.03,
        },
        {
            "id": "c-target",
            "quote": "This agreement shall automatically renew unless 90 days prior written notice is given.",
            "rrf_score": 0.02,
        },
    ]
    reranked = rerank_clauses(
        "automatically renew 90 days prior written notice",
        cands,
        reranker=LexicalReranker(),
        top_k=2,
    )
    assert reranked[0]["id"] == "c-target"
    assert reranked[0]["rerank_score"] > reranked[1]["rerank_score"]

    metrics = evaluate_reranking()
    assert metrics["questions"] == 40
    assert metrics["after_reranking"]["recall_at_10"] >= metrics["before_reranking"]["recall_at_10"]
    assert metrics["after_reranking"]["precision_at_1"] >= metrics["before_reranking"]["precision_at_1"]
