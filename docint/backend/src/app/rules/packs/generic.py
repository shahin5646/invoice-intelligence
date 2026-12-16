"""Generic fallback jurisdiction pack (arithmetic and core rules only)."""
from datetime import date
from decimal import Decimal

from app.extraction.normalize import Invoice
from app.money.parsing import clean
from app.reading.types import OcrDoc
from app.rules.registry import Rule


class GenericPack:
    code = "GENERIC"
    default_currency = None

    def detect(self, ocr: OcrDoc) -> float:
        return 0.0

    def normalise_tax_id(self, s: str) -> str:
        return clean(s).upper()

    def fiscal_year(self, d: date) -> str:
        return str(d.year)

    def tax_rate_set(self, as_of: date) -> set[Decimal]:
        return set()

    def expected_tax_lines(self, inv: Invoice) -> list[str]:
        return []

    def rules(self) -> list[Rule]:
        return []
