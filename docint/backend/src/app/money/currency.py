"""ISO 4217 currency resolution and decimal-place (exponent) lookup."""
from dataclasses import dataclass

from app.money.parsing import clean

UNAMBIGUOUS_TOKENS = {
    "BDT": "BDT",
    "TK": "BDT",
    "TK.": "BDT",
    "৳": "BDT",
    "INR": "INR",
    "₹": "INR",
    "USD": "USD",
    "US$": "USD",
    "EUR": "EUR",
    "€": "EUR",
    "GBP": "GBP",
    "£": "GBP",
    "JPY": "JPY",
    "KWD": "KWD",
    "CAD": "CAD",
    "AUD": "AUD",
    "SGD": "SGD",
    "AED": "AED",
    "SAR": "SAR",
}

AMBIGUOUS_SYMBOLS = {
    "$": {"USD", "CAD", "AUD", "SGD"},
    "RS": {"INR", "PKR", "NPR", "LKR"},
    "RS.": {"INR", "PKR", "NPR", "LKR"},
}

JURISDICTION_DEFAULT_CURRENCY = {
    "BD-VAT": "BDT",
    "IN-GST": "INR",
}

ISO_EXPONENTS = {
    "JPY": 0,
    "KRW": 0,
    "VND": 0,
    "KWD": 3,
    "BHD": 3,
    "OMR": 3,
    "JOD": 3,
    "TND": 3,
}


@dataclass(frozen=True)
class CurrencyResolution:
    code: str | None
    exponent: int
    flag: str | None = None


def currency_exponent(code: str | None) -> int:
    if not code:
        return 2
    return ISO_EXPONENTS.get(code.upper(), 2)


def resolve_currency(
    printed: str | None,
    *,
    jurisdiction: str = "GENERIC",
    tenant_default: str | None = None,
) -> CurrencyResolution:
    """Resolve printed currency without guessing ambiguous symbols ($ or Rs) on their own."""
    token = clean(printed).upper() if printed else ""
    if token:
        if token in UNAMBIGUOUS_TOKENS:
            code = UNAMBIGUOUS_TOKENS[token]
            return CurrencyResolution(code=code, exponent=currency_exponent(code))

        # Check if an unambiguous ISO code appears alongside an ambiguous symbol (e.g. "USD $" or "INR Rs").
        for part in token.split():
            if part in UNAMBIGUOUS_TOKENS:
                code = UNAMBIGUOUS_TOKENS[part]
                return CurrencyResolution(code=code, exponent=currency_exponent(code))

        if token in AMBIGUOUS_SYMBOLS:
            j_default = JURISDICTION_DEFAULT_CURRENCY.get(jurisdiction)
            if j_default and j_default in AMBIGUOUS_SYMBOLS[token]:
                return CurrencyResolution(code=j_default, exponent=currency_exponent(j_default))
            return CurrencyResolution(code=None, exponent=2, flag="AMBIGUOUS_CURRENCY")

        if len(token) == 3 and token.isalpha():
            return CurrencyResolution(code=token, exponent=currency_exponent(token))

        return CurrencyResolution(code=None, exponent=2, flag="AMBIGUOUS_CURRENCY")

    fallback = JURISDICTION_DEFAULT_CURRENCY.get(jurisdiction) or (
        tenant_default.upper() if tenant_default else None
    )
    if fallback:
        return CurrencyResolution(code=fallback, exponent=currency_exponent(fallback))
    return CurrencyResolution(code=None, exponent=2, flag="MISSING_CURRENCY")
