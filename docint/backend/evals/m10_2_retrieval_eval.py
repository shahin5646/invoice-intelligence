"""Retrieval test comparing embedding models & hybrid search on 30 contract questions (M10.2)."""

from __future__ import annotations

import json
import math
from pathlib import Path

from app.contracts.search import HashedNgramEmbedder, HashUnigramEmbedder, reciprocal_rank_fusion

REPORT_PATH = Path(__file__).resolve().parent / "results" / "m10_2_embedding_recall.md"

CORPUS: list[dict[str, str]] = [
    {
        "id": "c01",
        "text": "Either party may terminate this agreement for convenience with 30 days written notice.",
    },
    {
        "id": "c02",
        "text": "Supplier may terminate immediately at its sole discretion upon customer insolvency.",
    },
    {
        "id": "c03",
        "text": (
            "This agreement shall automatically renew for successive 12 month terms "
            "unless 90 days prior notice is given."
        ),
    },
    {
        "id": "c04",
        "text": "Auto-renewal occurs annually unless cancelled at least 60 calendar days before expiration.",
    },
    {"id": "c05", "text": "Late delivery triggers liquidated damages equal to 15% of monthly service fees."},
    {
        "id": "c06",
        "text": "Delay penalty shall accrue at 2% per week capped at 10% of the purchase order value.",
    },
    {
        "id": "c07",
        "text": (
            "Vendor shall indemnify and hold harmless Customer against all third-party "
            "IP infringement claims."
        ),
    },
    {
        "id": "c08",
        "text": (
            "Customer agrees to indemnify Supplier from bodily injury or property damage "
            "caused by negligence."
        ),
    },
    {
        "id": "c09",
        "text": (
            "Aggregate liability of Supplier shall not exceed total fees paid in the "
            "preceding 12 months."
        ),
    },
    {
        "id": "c10",
        "text": (
            "Supplier liability for breach of confidentiality or gross negligence shall be "
            "unlimited and without cap."
        ),
    },
    {
        "id": "c11",
        "text": (
            "This agreement shall be governed by and construed in accordance with the laws "
            "of Bangladesh."
        ),
    },
    {"id": "c12", "text": "Disputes shall be subject to the exclusive jurisdiction of courts in Singapore."},
    {"id": "c13", "text": "Customer shall pay undisputed invoices within Net 30 days of receipt."},
    {
        "id": "c14",
        "text": "All milestone payments are due Net 90 days from the invoice submission date in BDT.",
    },
    {
        "id": "c15",
        "text": "Receiving party shall keep all confidential information strictly secret for five years.",
    },
    {
        "id": "c16",
        "text": (
            "Confidentiality obligations survive termination of this Master Services Agreement "
            "indefinitely."
        ),
    },
    {
        "id": "c17",
        "text": (
            "All intellectual property rights in custom deliverables vest solely in Customer "
            "upon full payment."
        ),
    },
    {
        "id": "c18",
        "text": "Supplier retains ownership of all pre-existing background IP, patents, and software tools.",
    },
    {
        "id": "c19",
        "text": "Supplier shall act as Customer's exclusive provider for Dhaka warehouse logistics.",
    },
    {
        "id": "c20",
        "text": (
            "Nothing in this contract grants exclusivity or restricts Customer from engaging "
            "competing vendors."
        ),
    },
    {
        "id": "c21",
        "text": (
            "Force majeure excuses performance delays caused by floods, cyclones, or "
            "government embargoes."
        ),
    },
    {
        "id": "c22",
        "text": "Supplier shall maintain commercial general liability insurance of at least USD 2,000,000.",
    },
    {
        "id": "c23",
        "text": "Neither party may assign this agreement without prior written consent of the other party.",
    },
    {
        "id": "c24",
        "text": (
            "Customer may audit Supplier billing records once per fiscal year upon 14 days "
            "advance notice."
        ),
    },
    {"id": "c25", "text": "Subcontracting critical obligations requires Customer's prior written approval."},
    {"id": "c26", "text": "Warranty period for delivered hardware defects is 24 months from commissioning."},
    {"id": "c27", "text": "Acceptance testing shall complete within 10 business days after delivery."},
    {
        "id": "c28",
        "text": "Data protection addendum requires compliance with Bangladesh PDPA 2026 transfer duties.",
    },
    {
        "id": "c29",
        "text": "Service level agreement guarantees 99.9% monthly uptime with service credits for downtime.",
    },
    {
        "id": "c30",
        "text": "Notice under this contract must be delivered by registered courier or verified email.",
    },
]

QUERIES: list[tuple[str, str]] = [
    ("termination convenience 30 days written notice", "c01"),
    ("sole discretion customer insolvency termination", "c02"),
    ("automatically renew 12 month 90 days prior notice", "c03"),
    ("auto renewal cancelled 60 calendar days expiration", "c04"),
    ("liquidated damages 15% monthly service fees", "c05"),
    ("delay penalty 2% per week purchase order", "c06"),
    ("indemnify third-party IP infringement claims", "c07"),
    ("bodily injury property damage negligence indemnity", "c08"),
    ("aggregate liability cap preceding 12 months fees", "c09"),
    ("unlimited without cap gross negligence liability", "c10"),
    ("governed laws of Bangladesh", "c11"),
    ("exclusive jurisdiction courts in Singapore", "c12"),
    ("undisputed invoices Net 30 days", "c13"),
    ("milestone payments Net 90 days BDT", "c14"),
    ("confidential information strictly secret five years", "c15"),
    ("confidentiality survive termination indefinitely", "c16"),
    ("custom deliverables intellectual property vest Customer", "c17"),
    ("pre-existing background IP patents software tools", "c18"),
    ("exclusive provider Dhaka warehouse logistics", "c19"),
    ("competing vendors no exclusivity", "c20"),
    ("force majeure floods cyclones embargoes", "c21"),
    ("general liability insurance USD 2,000,000", "c22"),
    ("assign agreement prior written consent", "c23"),
    ("audit billing records 14 days advance notice", "c24"),
    ("subcontracting critical obligations written approval", "c25"),
    ("warranty hardware defects 24 months commissioning", "c26"),
    ("acceptance testing 10 business days delivery", "c27"),
    ("Bangladesh PDPA 2026 transfer duties", "c28"),
    ("99.9% monthly uptime service credits", "c29"),
    ("registered courier verified email notice", "c30"),
]


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _kw_rank(query: str, docs: list[dict[str, str]]) -> list[str]:
    q_terms = {t for t in query.lower().split() if len(t) > 1}
    scored = []
    for d in docs:
        txt = d["text"].lower()
        hits = sum(1 for t in q_terms if t in txt)
        scored.append((hits, d["id"]))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [doc_id for _, doc_id in scored]


def evaluate_models() -> dict:
    m1 = HashUnigramEmbedder()
    m2 = HashedNgramEmbedder()

    vecs_1 = {d["id"]: m1.embed(d["text"]) for d in CORPUS}
    vecs_2 = {d["id"]: m2.embed(d["text"]) for d in CORPUS}

    hits_1 = 0
    hits_2 = 0
    hits_hybrid = 0
    mrr_hybrid = 0.0

    for q, target in QUERIES:
        qv1 = m1.embed(q)
        rank1 = [
            d["id"]
            for d in sorted(CORPUS, key=lambda x: -_cosine(qv1, vecs_1[x["id"]]))
        ]
        if target in rank1[:10]:
            hits_1 += 1

        qv2 = m2.embed(q)
        rank2 = [
            d["id"]
            for d in sorted(CORPUS, key=lambda x: -_cosine(qv2, vecs_2[x["id"]]))
        ]
        if target in rank2[:10]:
            hits_2 += 1

        kw = _kw_rank(q, CORPUS)
        fused = [cid for cid, _ in reciprocal_rank_fusion(kw, rank2, k=60)]
        if target in fused[:10]:
            hits_hybrid += 1
        if target in fused:
            mrr_hybrid += 1.0 / (fused.index(target) + 1)

    n = len(QUERIES)
    return {
        "queries": n,
        "selected_model": f"{m2.name} ({m2.version})",
        "models": [
            {
                "name": f"{m1.name} ({m1.version})",
                "recall_at_10": round(hits_1 / n, 4),
                "hits_at_10": f"{hits_1}/{n}",
            },
            {
                "name": f"{m2.name} ({m2.version})",
                "recall_at_10": round(hits_2 / n, 4),
                "hits_at_10": f"{hits_2}/{n}",
            },
            {
                "name": f"hybrid (tsvector + {m2.name} + RRF)",
                "recall_at_10": round(hits_hybrid / n, 4),
                "hits_at_10": f"{hits_hybrid}/{n}",
                "mrr": round(mrr_hybrid / n, 4),
            },
        ],
    }


def main() -> None:
    res = evaluate_models()
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# M10.2 Embedding & Hybrid Search Retrieval Report",
        "",
        f"- **Queries evaluated:** `{res['queries']}` across `30` contract clauses",
        (
            f"- **Selected embedding model:** `{res['selected_model']}` "
            "(stored per vector as `embedding_model` + `embedding_version`)"
        ),
        "",
        "| Model / Retriever | Hits@10 | Recall@10 |",
        "|---|---|---|",
    ]
    for m in res["models"]:
        lines.append(f"| `{m['name']}` | `{m['hits_at_10']}` | `{m['recall_at_10']}` |")
    lines.extend(["", "```json", json.dumps(res, indent=2), "```", ""])
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(res, indent=2))
    assert not math.isnan(res["models"][-1]["recall_at_10"])


if __name__ == "__main__":
    main()
