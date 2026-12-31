"""Decide what a cell means: product code, person, usable label, or noise."""

from __future__ import annotations

import calendar
import re
from collections.abc import Set
from typing import Any

from rcc_graph.core.text import clean, keytext, norm, safe
from rcc_graph.ingest.context import Row

MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_name) if name}
_WEEKDAYS = {name.casefold() for name in calendar.day_name}

_PLACEHOLDERS = {
    "na", "n/a", "false", "true", "none", "unknown", "total", "tbd", "assignee", "assign", "unassigned", "yes",
    "no", "other", "[redacted]", "not applicable", "pending", "test", "blank",
}  # fmt: skip
_NOT_A_CODE = {
    "product", "promo", "service", "product name", "brand", "column", "none", "date", "campaign label", "name",
    "total",
}  # fmt: skip
_NOT_A_PERSON = {
    "cart", "phone", "evergreen", "vsl", "live", "other", "team", "name", "sales rep", "sales", "none", "n/a",
    "guru", "host", "speaker", "copywriter", "broadcaster", "brand manager", "moderator", "presenter", "developer",
    "assigned", "automated", "webinar", "all", "unconfirmed", "canceled", "cancelled", "fulfillment", "inbound",
    "outbound", "self checkout",
}  # fmt: skip
_NOT_IN_A_NAME = re.compile(
    r"(?i)\b(?:evergreen|everwebinar|team|cart|FE|launch|call in|only|rep|available|editorial|copy|deck|varies"
    r"|hand[s]?|live|offer|maybe|month|weekend|replay|stream|email|vsl|EG|AI|crash|mon|tue|tues|wed|thu|thur|fri"
    r"|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b|[()_]"
)


def usable(value: Any) -> bool:
    """True for text that can name an entity."""
    text = clean(value)
    return (
        1 < len(text) < 145
        and norm(text) not in _PLACEHOLDERS
        and bool(re.search("[A-Za-z]", text))
        and "@" not in text
        and "http" not in text.lower()
    )


def product_code(value: Any) -> str:
    text = clean(value)
    if re.match(r"(?i)^daily income trader\b", text):
        return "DIT"
    if norm(text) in _WEEKDAYS or norm(text) in _NOT_A_CODE:
        return ""
    return safe(text.upper(), 65) if usable(text) and len(text) <= 65 else ""


def split_people(value: Any) -> list[str]:
    pieces = re.split(r"[,;&/\n]|\s+\+\s+|\s+and\s+", clean(value), flags=re.I)
    return [name for name in map(clean, pieces) if usable(name)][:9]


def is_person(value: Any) -> bool:
    text = clean(value)
    words = text.split()
    if len(words) > 3 or _NOT_IN_A_NAME.search(text):
        return False
    if any(word.isupper() and len(word) > 2 for word in words) or text in {"AI", "EG", "FE"}:
        return False
    return (
        usable(text)
        and len(text) <= 53
        and bool(re.fullmatch(r"[^\W\d_][^\d@=:<>?!#]{0,52}", text))
        and norm(text) not in _NOT_A_PERSON
    )


def products_mentioned(codes: Set[str], text: Any) -> list[str]:
    """Known codes that appear as whole tokens. Prefixes never establish attribution."""
    upper = clean(text).upper()
    found: list[str] = []
    for token in re.findall(r"(?<![A-Z0-9])[A-Z][A-Z0-9]{2,6}(?![A-Z0-9])", upper):
        if token in codes and token not in found:
            found.append(token)
    if "DAILY INCOME TRADER" in upper and "DIT" not in found:
        found.append("DIT")
    return found[:4]


def header_map(row: Row) -> dict[str, int]:
    return {keytext(value): column for column, value in row.items() if isinstance(value, str) and len(value) < 120}


def pick(row: Row, headers: dict[str, int], *names: str) -> Any:
    """First non-empty value among several header spellings, or ""."""
    for name in names:
        value = row.get(headers[name]) if name in headers else None
        if clean(value):
            return value
    return ""


_CAMPAIGN_TABS = {
    "sms", "dit sms", "mobile app push", "2026 copy", "journey tracker", "promo reference guide", "changelog",
    "campaign labels",
}  # fmt: skip


def tab_mode(book: int, title: str) -> str:
    """Choose the adapter for a tab. Unknown layouts fall back to row evidence only."""
    t = keytext(title)
    if book == 3:
        return "Planning"
    if book == 1 and t in ("breakdown sales", "recurly data", "purchase data"):
        return "Sales"
    if (
        (book == 1 and t == "summary webinar stats")
        or (book == 5 and t in MONTHS)
        or (book == 7 and t.startswith("live schedule"))
        or (book == 15 and t.startswith("kpis "))
    ):
        return "Events"
    if book == 8 and re.fullmatch(r"[a-z]+ dit (?:by day|day by day|day to day) 20\d\d", t):
        return "Daily KPIs"
    if book == 10:
        return "Calendar"
    if book == 4 and ("matrix" in t or t in _CAMPAIGN_TABS):
        return "Campaigns"
    if book in (14, 15) and ("sms" in t or "email" in t or "notifications" in t):
        return "Campaigns"
    if (
        book in (2, 6, 11, 12, 13, 16, 17)
        or (book == 5 and t in {"legend", "evergreen"})
        or (book == 7 and t in {"cart qc", "room links"})
    ):
        return "Operations"
    return "Evidence"
