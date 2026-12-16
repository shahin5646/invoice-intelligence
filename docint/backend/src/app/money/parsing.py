import re
import unicodedata
from decimal import Decimal

BENGALI = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
CURRENCY = re.compile(r"(?i)^(?:BDT|INR|USD|Tk\.?|Rs\.?|৳|₹|\$)\s*|\s*(?:BDT|INR|USD|Tk\.?|/-|৳|₹)$")
NUMBER = re.compile(r"""-?(?:\d+                       # 1234567
                        |\d{1,3}(?:,\d{3})+          # 1,234,567
                        |\d{1,2}(?:,\d{2})*,\d{3}    # 12,34,567
                        )(?:\.\d+)?""", re.VERBOSE)

def clean(s: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", s).translate(BENGALI).split())

def parse_amount(printed: str, exponent: int = 2) -> Decimal | None:
    """None means 'ambiguous or unreadable': flag it, never guess."""
    s = CURRENCY.sub("", clean(printed)).strip()
    s = CURRENCY.sub("", s).strip()
    if not NUMBER.fullmatch(s):
        return None
    if "." in s and len(s.split(".")[1]) > exponent:
        return None
    return Decimal(s.replace(",", ""))

def in_evidence(value: str, cited_lines: list[str]) -> bool:
    """The copied value must appear whole in the cited lines: '100' must not match '1,100'."""
    v, text = clean(value).casefold(), clean(" ".join(cited_lines)).casefold()
    if not v:
        return False
    return re.search(rf"(?<!\w)(?<!\d[.,]){re.escape(v)}(?!\w)(?![.,]\d)", text) is not None
