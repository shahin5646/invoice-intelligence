"""Date normalisation with Bengali-digit support and ambiguity flagging."""
import re
from datetime import date, datetime

from app.money.parsing import clean

ISO_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
NUMERIC_RE = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$")
NAMED_MONTH_FORMATS = ("%d %b %Y", "%d-%b-%Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y")
DAY_FIRST_JURISDICTIONS = {"BD-VAT", "IN-GST"}


def parse_date(raw: str | None, *, jurisdiction: str = "GENERIC") -> tuple[date | None, str | None]:
    """Return (date, flag). Never guesses when day vs month is ambiguous."""
    if not raw:
        return None, None
    s = clean(raw)
    if not s:
        return None, None

    if m := ISO_RE.fullmatch(s):
        try:
            return date(int(m[1]), int(m[2]), int(m[3])), None
        except ValueError:
            return None, "INVALID_DATE"

    for fmt in NAMED_MONTH_FORMATS:
        try:
            return datetime.strptime(s, fmt).date(), None
        except ValueError:
            continue

    if m := NUMERIC_RE.fullmatch(s):
        first, second, year = int(m[1]), int(m[2]), int(m[3])
        if jurisdiction in DAY_FIRST_JURISDICTIONS:
            try:
                return date(year, second, first), None
            except ValueError:
                return None, "INVALID_DATE"

        # GENERIC: resolve only when one component exceeds 12 or both are equal.
        if first > 12:
            try:
                return date(year, second, first), None
            except ValueError:
                return None, "INVALID_DATE"
        if second > 12:
            try:
                return date(year, first, second), None
            except ValueError:
                return None, "INVALID_DATE"
        if first == second:
            try:
                return date(year, second, first), None
            except ValueError:
                return None, "INVALID_DATE"
        try:
            dmy = date(year, second, first)
            mdy = date(year, first, second)
        except ValueError:
            return None, "INVALID_DATE"
        return dmy, f"AMBIGUOUS_DATE ({dmy.isoformat()} [dd/mm] or {mdy.isoformat()} [mm/dd])"

    return None, "AMBIGUOUS_DATE"
