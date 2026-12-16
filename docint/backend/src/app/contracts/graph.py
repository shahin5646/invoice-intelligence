"""Contract analysis LangGraph subgraph with parallel Send term extraction and quote checks (M10.1)."""

from __future__ import annotations

import operator
import re
from dataclasses import dataclass, field
from typing import Annotated, Any, NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

CLAUSE_TAXONOMY = (
    "termination",
    "auto_renewal",
    "penalty",
    "indemnity",
    "liability_cap",
    "governing_law",
    "payment_terms",
    "confidentiality",
    "ip",
    "exclusivity",
)

_HEADING_RE = re.compile(
    r"(?m)^(?:\d+(?:\.\d+)*\.?\s+|(?:Section|Article|Clause)\s+[0-9IVXLC]+[.:]?\s+)(.+)$"
)
_DAYS_RE = re.compile(r"\b(\d{1,4})\s+days?\b", re.IGNORECASE)
_NET_DAYS_RE = re.compile(r"\bnet\s+(\d{1,4})\b", re.IGNORECASE)
_PCT_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*%")

_TAXONOMY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("auto_renewal", ("auto-renew", "automatic renewal", "automatically renew")),
    ("termination", ("terminat", "notice period")),
    ("penalty", ("penalty", "liquidated damages")),
    ("indemnity", ("indemnif", "hold harmless")),
    ("liability_cap", ("liability", "limitation of liability", "uncapped", "unlimited")),
    ("governing_law", ("governing law", "jurisdiction", "laws of")),
    ("payment_terms", ("payment", "net ", "invoice due")),
    ("confidentiality", ("confidential", "non-disclosure", "nda")),
    ("ip", ("intellectual property", "copyright", "patent", "ownership")),
    ("exclusivity", ("exclusiv", "sole supplier", "non-compete")),
)


@dataclass(frozen=True)
class ContractRiskConfig:
    max_auto_renewal_notice_days: int = 60
    max_penalty_pct: float = 10.0
    max_payment_days: int = 60
    allowed_governing_laws: frozenset[str] = field(
        default_factory=lambda: frozenset({"bangladesh", "india"})
    )


class ContractState(TypedDict):
    doc_id: str
    tenant_id: str
    pages: list[dict[str, Any]]  # [{"page": 1, "text": "..."}]
    clauses: NotRequired[list[dict[str, Any]]]
    extracted_terms: Annotated[list[dict[str, Any]], operator.add]
    verified_terms: NotRequired[list[dict[str, Any]]]
    dropped_quotes: NotRequired[list[dict[str, Any]]]
    risk_findings: NotRequired[list[dict[str, Any]]]
    report: NotRequired[dict[str, Any]]


def segment_pages(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Split pages into clauses using numbered/headed sections, preserving page and char offsets."""
    clauses: list[dict[str, Any]] = []
    idx = 0
    for page_obj in pages:
        page_no = int(page_obj["page"])
        text = str(page_obj["text"])
        matches = list(_HEADING_RE.finditer(text))
        if not matches:
            stripped = text.strip()
            if stripped:
                idx += 1
                start = text.find(stripped)
                clauses.append(
                    {
                        "clause_id": f"c{idx}",
                        "heading": f"Page {page_no}",
                        "text": stripped,
                        "page": page_no,
                        "char_start": start,
                        "char_end": start + len(stripped),
                    }
                )
            continue

        for i, m in enumerate(matches):
            start = m.start()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            raw_chunk = text[start:end]
            trimmed = raw_chunk.rstrip()
            idx += 1
            clauses.append(
                {
                    "clause_id": f"c{idx}",
                    "heading": m.group(1).strip(),
                    "text": trimmed,
                    "page": page_no,
                    "char_start": start,
                    "char_end": start + len(trimmed),
                }
            )
    return clauses


class DefaultContractService:
    """Deterministic clause classifier and term extractor (overridable by LLM adapter)."""

    async def classify_clause(self, clause: dict[str, Any]) -> str:
        blob = f"{clause.get('heading', '')} {clause.get('text', '')}".lower()
        for label, kws in _TAXONOMY_KEYWORDS:
            if any(k in blob for k in kws):
                return label
        return "termination"

    async def extract_clause_terms(self, clause: dict[str, Any]) -> list[dict[str, Any]]:
        text = str(clause["text"])
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        quote = lines[-1] if len(lines) > 1 else text.strip()
        notice_days = None
        if m := _DAYS_RE.search(text):
            notice_days = int(m.group(1))
        elif m := _NET_DAYS_RE.search(text):
            notice_days = int(m.group(1))
        pct = None
        if m := _PCT_RE.search(text):
            pct = float(m.group(1))

        return [
            {
                "clause_id": clause["clause_id"],
                "category": clause.get("category", "termination"),
                "page": clause["page"],
                "notice_days": notice_days,
                "percentage": pct,
                "quote": quote,
            }
        ]


def evaluate_contract_risk_rules(
    verified_terms: list[dict[str, Any]],
    cfg: ContractRiskConfig,
) -> list[dict[str, Any]]:
    """Deterministic risk rules over quote-verified extracted terms."""
    findings: list[dict[str, Any]] = []
    for term in verified_terms:
        cat = term.get("category")
        quote_low = str(term.get("quote", "")).lower()
        days = term.get("notice_days")
        pct = term.get("percentage")

        if cat == "auto_renewal" and days is not None and days > cfg.max_auto_renewal_notice_days:
            findings.append(
                {
                    "rule_id": "R01",
                    "severity": "high",
                    "message": (
                        f"Auto-renewal notice period ({days} days) exceeds "
                        f"{cfg.max_auto_renewal_notice_days} days"
                    ),
                    **term,
                }
            )
        if cat == "liability_cap" and any(
            w in quote_low for w in ("unlimited", "uncapped", "no cap", "without limit")
        ):
            findings.append(
                {
                    "rule_id": "R02",
                    "severity": "high",
                    "message": "Uncapped or unlimited liability clause",
                    **term,
                }
            )
        if cat == "termination" and any(
            w in quote_low
            for w in (
                "sole discretion",
                "vendor only",
                "one-sided",
                "at any time without cause by supplier",
            )
        ):
            findings.append(
                {
                    "rule_id": "R03",
                    "severity": "medium",
                    "message": "Potentially one-sided termination right",
                    **term,
                }
            )
        if cat == "penalty" and pct is not None and pct > cfg.max_penalty_pct:
            findings.append(
                {
                    "rule_id": "R04",
                    "severity": "high",
                    "message": f"Penalty rate ({pct}%) exceeds {cfg.max_penalty_pct}%",
                    **term,
                }
            )
        if cat == "payment_terms" and days is not None and days > cfg.max_payment_days:
            findings.append(
                {
                    "rule_id": "R05",
                    "severity": "medium",
                    "message": f"Payment terms ({days} days) exceed {cfg.max_payment_days} days",
                    **term,
                }
            )
        if cat == "governing_law" and not any(
            law in quote_low for law in cfg.allowed_governing_laws
        ):
            findings.append(
                {
                    "rule_id": "R06",
                    "severity": "medium",
                    "message": "Unusual governing law outside configured jurisdictions",
                    **term,
                }
            )
    return findings


def build_contract_graph(
    svc=None,
    *,
    risk_config: ContractRiskConfig | None = None,
):
    """Build and compile the M10.1 contract analysis subgraph."""
    service = svc or DefaultContractService()
    cfg = risk_config or ContractRiskConfig()

    async def segment(state: ContractState) -> dict[str, Any]:
        return {"clauses": segment_pages(state["pages"])}

    async def classify_clauses(state: ContractState) -> dict[str, Any]:
        labeled = []
        for clause in state.get("clauses", []):
            cat = await service.classify_clause(clause)
            labeled.append({**clause, "category": cat})
        return {"clauses": labeled}

    def fan_out_extract(state: ContractState) -> list[Send]:
        return [
            Send(
                "extract_terms",
                {
                    "clause": c,
                    "doc_id": state["doc_id"],
                    "tenant_id": state["tenant_id"],
                },
            )
            for c in state.get("clauses", [])
        ]

    async def extract_terms(payload: dict[str, Any]) -> dict[str, Any]:
        terms = await service.extract_clause_terms(payload["clause"])
        return {"extracted_terms": terms}

    async def verify_quotes(state: ContractState) -> dict[str, Any]:
        page_map = {int(p["page"]): str(p["text"]) for p in state["pages"]}
        verified: list[dict[str, Any]] = []
        dropped: list[dict[str, Any]] = []

        for term in state.get("extracted_terms", []):
            quote = str(term.get("quote") or "")
            page_no = int(term.get("page") or 1)
            page_text = page_map.get(page_no, "")
            pos = page_text.find(quote) if quote else -1
            if not quote or pos < 0:
                dropped.append({**term, "flag": "UNVERIFIED_QUOTE"})
                continue
            verified.append(
                {
                    **term,
                    "char_start": pos,
                    "char_end": pos + len(quote),
                }
            )
        return {"verified_terms": verified, "dropped_quotes": dropped}

    async def risk_rules(state: ContractState) -> dict[str, Any]:
        findings = evaluate_contract_risk_rules(state.get("verified_terms", []), cfg)
        return {"risk_findings": findings}

    async def report(state: ContractState) -> dict[str, Any]:
        doc_id = state["doc_id"]
        findings_out = [
            {
                "rule_id": f["rule_id"],
                "severity": f["severity"],
                "category": f["category"],
                "message": f["message"],
                "citation": {
                    "doc_id": doc_id,
                    "page": f["page"],
                    "char_start": f["char_start"],
                    "char_end": f["char_end"],
                    "quote": f["quote"],
                },
            }
            for f in state.get("risk_findings", [])
        ]
        return {
            "report": {
                "doc_id": doc_id,
                "clause_count": len(state.get("clauses", [])),
                "verified_term_count": len(state.get("verified_terms", [])),
                "dropped_unverified_count": len(state.get("dropped_quotes", [])),
                "findings": findings_out,
                "requires_approver": True,
                "disclaimer": (
                    "This report flags contract clauses for human review and is not legal advice."
                ),
            }
        }

    g = StateGraph(ContractState)
    g.add_node("segment", segment)
    g.add_node("classify_clauses", classify_clauses)
    g.add_node("extract_terms", extract_terms)
    g.add_node("verify_quotes", verify_quotes)
    g.add_node("risk_rules", risk_rules)
    g.add_node("report", report)

    g.add_edge(START, "segment")
    g.add_edge("segment", "classify_clauses")
    g.add_conditional_edges("classify_clauses", fan_out_extract, ["extract_terms"])
    g.add_edge("extract_terms", "verify_quotes")
    g.add_edge("verify_quotes", "risk_rules")
    g.add_edge("risk_rules", "report")
    g.add_edge("report", END)

    return g.compile()
