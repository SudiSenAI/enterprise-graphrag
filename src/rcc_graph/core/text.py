"""Normalisation rules shared by every adapter.

Node IDs are hashes of values that pass through these functions, so changing any
of them changes entity identity across the whole graph.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import date, datetime
from datetime import time as clock
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from typing import Any

_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%b %d, %Y", "%B %d, %Y", "%m/%d/%Y %H:%M:%S")
_TIME_FORMATS = ("%H:%M:%S", "%H:%M", "%I:%M%p", "%I:%M:%S%p", "%I%p")

# URLs, emails, long opaque tokens, US phone numbers, long digit runs, inline credentials.
_SENSITIVE = re.compile(
    r"(?i)(?:https?://|www\.)\S+"
    r"|\S+@\S+"
    r"|(?:\b[\w-]{25,}\b(?=\d|\b)(?<![a-z]{25}))"
    r"|(?:\+?1[\s.-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}"
    r"|\b\d{9,}\b"
    r"|(?:password|bearer|secret|api.key|token)\s*[:= ]\s*\S+"
)
REDACTED = "[redacted]"


def clean(value: Any) -> str:
    """Render any cell value as single-spaced NFKC text."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, (date, clock)):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return " ".join(unicodedata.normalize("NFKC", str(value)).replace("\x00", " ").split())


def norm(value: Any) -> str:
    return clean(value).casefold()


def keytext(value: Any) -> str:
    """Header/tab-name key: lowercase alphanumerics separated by single spaces."""
    return re.sub("[^a-z0-9]+", " ", norm(value)).strip()


def hashid(*parts: Any) -> str:
    payload = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()[:32]


def day(value: Any) -> str:
    """ISO date for a cell, or "" when it is not a plausible date."""
    if isinstance(value, datetime):
        return value.date().isoformat() if 2000 <= value.year <= 2100 else ""
    if isinstance(value, date):
        return value.isoformat()
    text = clean(value)
    if not text or not re.search(r"\d{2}", text):
        return ""
    for fmt in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        return parsed.isoformat() if 2000 <= parsed.year <= 2100 else ""
    return ""


def minute(value: Any) -> str:
    """HH:MM for a cell, or ""."""
    if isinstance(value, (clock, datetime)):
        return value.strftime("%H:%M")
    text = clean(value).upper().replace(".", ":")
    text = re.sub(r"\s+(ET|EST|EDT)$", "", text).replace(" ", "")
    return _parse_clock(text)


@lru_cache(maxsize=4000)
def _parse_clock(text: str) -> str:
    if not text:
        return ""
    for fmt in _TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt).strftime("%H:%M")
        except ValueError:
            continue
    return ""


def cents(value: Any) -> int | None:
    """Integer cents, or None when the cell holds no amount. Accepts "$1,200.40" and "(1,200.40)"."""
    if value is None or isinstance(value, bool):
        return None
    text = clean(value).replace("$", "").replace(",", "").strip()
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    if not re.fullmatch(r"-?\d{1,13}(?:\.\d+)?", text):
        return None
    return int((Decimal(text) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def money(amount_cents: int | None) -> str:
    return "unavailable" if amount_cents is None else f"${Decimal(amount_cents) / 100:,.2f}"


def percent(numerator: int | None, denominator: int | None) -> str | None:
    if denominator is None or denominator <= 0 or numerator is None:
        return None
    value = Decimal(numerator) * 100 / Decimal(denominator)
    return f"{value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}%"


def safe(value: Any, limit: int = 240) -> str:
    """Cell text with contact details and credentials masked."""
    return _SENSITIVE.sub(REDACTED, clean(value))[:limit]
