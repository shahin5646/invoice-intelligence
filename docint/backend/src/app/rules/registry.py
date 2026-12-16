"""Pure-function rule registry, Issue model, and JurisdictionPack protocol."""
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal, Protocol

from app.extraction.normalize import Invoice
from app.reading.types import OcrDoc

Severity = Literal["hard", "soft", "not_evaluated"]


@dataclass(frozen=True)
class Issue:
    rule_id: str
    severity: Severity
    fields: tuple[str, ...]
    message: str
    expected: str | None = None
    actual: str | None = None


@dataclass(frozen=True)
class RuleContext:
    """Database and tenant-config facts loaded ahead of time so rules stay pure."""

    jurisdiction: str = "GENERIC"
    existing_business_keys: frozenset[tuple] = frozenset()
    near_duplicate_keys: frozenset[tuple] = frozenset()
    existing_invoice_numbers: frozenset[str] = frozenset()
    is_tenant_issued: bool = False
    issued_serial_numbers: tuple[int, ...] = ()
    vat_rates: frozenset[Decimal] = frozenset()
    evidence_flags: dict[str, tuple[str, ...]] = field(default_factory=dict)
    norm_flags: dict[str, list[str]] = field(default_factory=dict)
    round_off_limit: Decimal = Decimal("1.00")
    line_tolerance: Decimal | None = None
    buyer_bin_required_above: Decimal = Decimal("25000")  # UNVERIFIED (confirm with a VAT practitioner)
    sd_before_vat: bool = True
    secondary_equivalent: Decimal | None = None
    base_amount: Decimal | None = None
    fx_source: str | None = None
    fx_date: date | None = None
    as_of: date | None = None
    qr_payload: dict | None = None
    qr_verified: bool = False
    ocr_text: str = ""
    vendor_master_tax_id: str | None = None
    vendor_master_name: str | None = None
    vendor_master_aliases: frozenset[str] = frozenset()


RuleFn = Callable[[Invoice, RuleContext], list[Issue]]


@dataclass(frozen=True)
class Rule:
    rule_id: str
    severity: Severity
    fn: RuleFn


class JurisdictionPack(Protocol):
    code: str
    default_currency: str | None

    def detect(self, ocr: OcrDoc) -> float: ...
    def normalise_tax_id(self, s: str) -> str: ...
    def fiscal_year(self, d: date) -> str: ...
    def tax_rate_set(self, as_of: date) -> set[Decimal]: ...
    def expected_tax_lines(self, inv: Invoice) -> list[str]: ...
    def rules(self) -> list[Rule]: ...


class RuleRegistry:
    """Registry of pure validation rules keyed by rule_id."""

    def __init__(self) -> None:
        self._rules: dict[str, Rule] = {}

    def register(self, rule: Rule) -> Rule:
        self._rules[rule.rule_id] = rule
        return rule

    def get(self, rule_id: str) -> Rule:
        return self._rules[rule_id]

    def all(self) -> list[Rule]:
        return list(self._rules.values())

    def run(
        self, invoice: Invoice, ctx: RuleContext, rule_ids: Sequence[str] | None = None
    ) -> list[Issue]:
        selected = [self._rules[rid] for rid in rule_ids] if rule_ids is not None else self.all()
        issues: list[Issue] = []
        for rule in selected:
            issues.extend(rule.fn(invoice, ctx))
        return issues


def verdict_from_issues(issues: Sequence[Issue]) -> dict:
    """Convert rule issues into the graph verdict dict."""
    flags = sorted({issue.rule_id for issue in issues})
    hard = any(issue.severity == "hard" for issue in issues)
    needs_approver = any(issue.rule_id == "V14" for issue in issues)
    return {"flags": flags, "hard": hard, "needs_approver": needs_approver}
