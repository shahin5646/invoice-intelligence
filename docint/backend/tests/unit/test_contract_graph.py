"""Unit tests for the M10.1 contract analysis subgraph."""

import asyncio

from app.contracts.graph import DefaultContractService, build_contract_graph


class _FabricatingContractService(DefaultContractService):
    async def extract_clause_terms(self, clause: dict) -> list[dict]:
        terms = await super().extract_clause_terms(clause)
        if clause.get("category") == "penalty":
            # Add a hallucinated quote that is NOT a substring of the contract
            terms.append(
                {
                    "clause_id": clause["clause_id"],
                    "category": "penalty",
                    "page": clause["page"],
                    "notice_days": None,
                    "percentage": 50.0,
                    "quote": "Fabricated quote not present in source text",
                }
            )
        return terms


SAMPLE_PAGES = [
    {
        "page": 1,
        "text": (
            "1. Auto-Renewal\n"
            "This agreement shall automatically renew unless written notice is given 90 days prior.\n"
            "2. Liability Cap\n"
            "Supplier liability shall be unlimited and without cap for all claims.\n"
            "3. Termination\n"
            "Supplier may terminate at its sole discretion with 15 days notice.\n"
        ),
    },
    {
        "page": 2,
        "text": (
            "4. Penalty and Liquidated Damages\n"
            "Late delivery triggers a penalty of 15% of monthly fees.\n"
            "5. Payment Terms\n"
            "Customer shall pay all undisputed invoices on Net 90 terms.\n"
            "6. Governing Law\n"
            "This agreement is governed by the laws of Singapore.\n"
        ),
    },
]


def test_contract_graph_parallel_send_verifies_quotes_and_drops_fabricated():
    graph = build_contract_graph(_FabricatingContractService())
    result = asyncio.run(
        graph.ainvoke(
            {
                "doc_id": "contract-1",
                "tenant_id": "tenant-1",
                "pages": SAMPLE_PAGES,
                "extracted_terms": [],
            }
        )
    )

    page_map = {p["page"]: p["text"] for p in SAMPLE_PAGES}
    report = result["report"]
    assert report["clause_count"] == 6
    assert report["dropped_unverified_count"] == 1
    assert report["requires_approver"] is True
    assert "not legal advice" in report["disclaimer"].lower()

    rule_ids = {f["rule_id"] for f in report["findings"]}
    assert rule_ids == {"R01", "R02", "R03", "R04", "R05", "R06"}

    for finding in report["findings"]:
        cit = finding["citation"]
        src = page_map[cit["page"]]
        assert cit["quote"] in src
        assert src[cit["char_start"] : cit["char_end"]] == cit["quote"]
