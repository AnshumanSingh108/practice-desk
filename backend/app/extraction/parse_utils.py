import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

_MONEY = re.compile(r"^\(?-?\d[\d,]*(\.\d+)?\)?$")
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]$")
_GSTIN_TOKEN = re.compile(r"\b[0-9OSIL][0-9OSIL][A-Z0-9]{13}\b")

_TO_DIGIT = {"O": "0", "S": "5", "I": "1", "L": "1", "B": "8", "Z": "2"}
_TO_LETTER = {"0": "O", "5": "S", "1": "I", "8": "B", "2": "Z"}


def parse_money(text: str | None) -> Decimal | None:
    """'4,230.00' -> Decimal; '(12.50)' -> -12.50; '' / '-' / 'abc' -> None (missing, NOT zero)."""
    if text is None:
        return None
    t = re.sub(r"(?i)\b(inr|rs\.?|usd|eur|gbp)\b|[₹$€£]", "", text).strip().replace(" ", "")
    if not t or not _MONEY.match(t):
        return None
    neg = t.startswith("(") or t.startswith("-")
    try:
        v = Decimal(t.strip("()-").replace(",", ""))
    except InvalidOperation:
        return None
    return -v if neg else v


def money_str(v: Decimal | None) -> str | None:
    return None if v is None else f"{v:.2f}"


def parse_qty(text: str | None) -> tuple[Decimal | None, str | None]:
    """'45 KG' -> (45, 'KG'); '17EA' -> (17, 'EA'); '12' -> (12, None); 'SEA' -> (None, None)."""
    if not text:
        return None, None
    m = re.match(r"^\s*(\d[\d,]*(?:\.\d+)?)\s*([A-Za-z/]{1,8})?\s*$", text)
    if not m:
        return None, None
    return Decimal(m.group(1).replace(",", "")), (m.group(2) or None)


_DATE_FORMATS = ("%d %b %Y", "%d %B %Y", "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d.%m.%Y", "%b %d, %Y")


def parse_date(text: str | None) -> str | None:
    if not text:
        return None
    t = re.sub(r"\s+", " ", text.strip()).title()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(t, fmt).date().isoformat()
        except ValueError:
            continue
    return None


DATE_IN_TEXT = re.compile(
    r"\b(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4}|\d{4}-\d{2}-\d{2})\b")


def is_valid_gstin(s: str) -> bool:
    """Format check only. The 15th character is a checksum we do not verify (sample ids are fictional)."""
    return bool(GSTIN_RE.match(s))


def gstin_candidate(s: str) -> str | None:
    """If `s` is 15 chars but fails the format, suggest a position-aware OCR fix (O->0, S->5 ...). Suggestion only."""
    s = s.strip().upper()
    if len(s) != 15 or is_valid_gstin(s):
        return None
    digit_slots = {0, 1, 7, 8, 9, 10}
    letter_slots = {2, 3, 4, 5, 6, 11}
    out = []
    for i, ch in enumerate(s):
        if i in digit_slots:
            out.append(_TO_DIGIT.get(ch, ch))
        elif i in letter_slots:
            out.append(_TO_LETTER.get(ch, ch))
        else:
            out.append(ch)
    cand = "".join(out)
    return cand if is_valid_gstin(cand) and cand != s else None


def find_gstin_like(text: str) -> str | None:
    m = _GSTIN_TOKEN.search(text.upper())
    return m.group(0) if m else None
