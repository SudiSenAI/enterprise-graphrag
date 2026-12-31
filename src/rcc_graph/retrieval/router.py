"""Map a question to one supported operation with explicit rules. No model takes part."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from rcc_graph.core.text import norm
from rcc_graph.retrieval.revision import Revision

Route = Literal["path", "between", "calc", "search", "note"]


@dataclass(frozen=True)
class Plan:
    route: Route
    args: dict[str, Any] = field(default_factory=dict)


_MONTH_NUMBERS = {
    name.lower(): number
    for number in range(1, 13)
    for name in (calendar.month_name[number], calendar.month_abbr[number])
}
# Patterns over entities that carry no event date.
_UNDATED = {
    "roles", "developers", "features", "journey_projects", "journeys", "rooms", "pages", "changes", "risk",
    "plants", "kpis", "issues",
}  # fmt: skip


@dataclass(frozen=True)
class _Question:
    raw: str
    text: str  # normalised
    domain: str
    product: str
    person: str
    years: list[int]
    dates: list[str]
    months: list[int]

    def has(self, pattern: str) -> bool:
        return bool(re.search(pattern, self.text))


def _read(question: str, revision: Revision) -> _Question:
    raw = question.strip()
    text = norm(raw)
    aurora = re.search(r"aurora|manufacturing|plant|risk flags?|department.*risk", text)
    domain = "Aurora" if aurora else "Company"
    months = [_MONTH_NUMBERS[word] for word in re.findall("[a-z]+", text) if word in _MONTH_NUMBERS]
    quarter = re.search(r"\bq([1234])\b", text)
    if quarter:
        months = [3 * int(quarter[1]) - 2, 3 * int(quarter[1])]
    return _Question(
        raw=raw,
        text=text,
        domain=domain,
        product="DIT" if "daily income trader" in text else revision.product_in(text, domain),
        person=revision.person_in(text, domain),
        years=[int(year) for year in re.findall(r"\b20\d\d\b", text)],
        dates=re.findall(r"\b20\d\d-\d\d-\d\d\b", text),
        months=months,
    )


def plan_question(question: str, revision: Revision) -> Plan:
    q = _read(question, revision)
    today = revision.reference_date
    year = q.years[0] if q.years else today.year
    start, end = (q.months[0], q.months[-1]) if q.months else (1, 12)
    if len(set(q.years)) > 1 or start > end:
        return _note("Choose a single calendar year per query. YTD return handles its prior-year comparison.")
    try:
        until = date.fromisoformat(q.dates[-1]) if q.dates else min(today, date(year, 12, 31))
    except ValueError:
        return _note(f"{q.dates[-1]} is not a calendar date.")
    if _is_financial(q):
        return _plan_calculation(q, today, year, start, end, until)

    pattern = _pattern_for(q)
    if not pattern:
        if q.person and q.product:
            return Plan("between", {"left": q.person, "right": q.product, "domain": q.domain})
        if not q.person:
            return Plan("search", {"domain": q.domain})
        pattern = "roles"
    first = last = ""
    if pattern not in _UNDATED:
        if q.dates:
            first, last = q.dates[0], q.dates[-1]
        elif q.years or q.months:
            first = f"{year}-{start:02}-01"
            last = f"{year}-{end:02}-{calendar.monthrange(year, end)[1]:02}"
    return Plan(
        "path",
        {
            "pattern": pattern,
            "product": q.product,
            "person": q.person,
            "domain": q.domain,
            "start": first,
            "end": last,
        },
    )


def _note(text: str) -> Plan:
    return Plan("note", {"note": text})


def _is_financial(q: _Question) -> bool:
    return (
        q.domain == "Company"
        and q.has(
            r"\b(revenue|ytd|roi|gross|earn(?:ed|ings)?|year.to.date|return on investment|how much|sales total)\b"
        )
        and not q.has(r"\b(who|which|paths?|trace|sellers|reps?)\b")
    )


def _plan_calculation(q: _Question, today: date, year: int, start: int, end: int, until: date) -> Plan:
    asks_net = q.has(r"\bnet\b") and not q.has(r"\broi\b")
    if asks_net or q.has(r"\b(profit|net income|salary|margin|refunds?|cash flow)\b"):
        return _note(
            "This calculator covers webinar gross, YTD ROI and YoY gross growth. "
            "That metric needs a separate source mapping."
        )
    product = q.product
    if q.has(r"\b(all (products|webinars)|overall|company.wide)\b"):
        product = "ALL"
    if not product:
        without_metrics = re.sub(r"\b(?:YTD|ROI|USD|Q[1-4])\b", "", q.raw)
        if re.search(r"\b[A-Z]{2,6}\b", without_metrics) or q.has(r"\b(for|from) [a-z]{2,} (product|sales)\b"):
            return _note("Unrecognized product. Use its exact graph code, or ask for all products.")
    if year > today.year or (q.dates and until > today):
        return _note("That period is later than the selected data cut.")

    if q.has(r"roi|return|growth|yoy|year.over.year"):
        metric = "ytd_return"
    elif q.has(r"ytd|year.to.date"):
        metric = "ytd_revenue"
    else:
        metric = "monthly_revenue"
    if metric != "monthly_revenue" and q.months:
        until = min(until, date(year, end, calendar.monthrange(year, end)[1]))
    return Plan(
        "calc",
        {
            "metric": metric,
            "as_of": str(until),
            "product": product or "DIT",
            "start_month": start,
            "end_month": end if q.months else None,
        },
    )


def _pattern_for(q: _Question) -> str:
    """First rule that matches wins, so specific subjects come before general ones."""
    has, text = q.has, q.text
    if q.domain == "Aurora":
        if "risk" in text:
            return "risk"
        if has("priority|issue"):
            return "issues"
        return "plants" if "plant" in text else "kpis"
    if has(r"\b(pdf|documents?)\b"):
        return "pdf_roles" if has("assign|responsible") else "documents"
    if has(r"\b(journeys?|automation)\b"):
        return "journeys" if q.product else "journey_projects"
    if has(r"funnel|rooms?|landing page"):
        return "pages" if "page" in text else "rooms"
    if has(r"feature|requested|capabilit"):
        return "features"
    if has(r"changelog|control|changed"):
        return "changes"
    if has(r"\b(aws|databases?|developers?|assets?)\b"):
        return "developers"
    if has(r"fulfill|mentor"):
        return "fulfillment"
    if has(r"article|news|ticker|editorial"):
        return "articles"
    if has(r"customer|buyers?|purchas"):
        if "plan" in text:
            return "plans"
        return "customers" if has("present|speaker|webinar|host") else "buyers"
    if has("moderator|moderated|moderates"):
        return "staff_and_host" if has("host|present|speaker") else "moderators"
    if has("copywrit|wrote|deck"):
        return "decks" if has("deck|webinar") else "copies"
    if "sms" in text and has("webinar|session|sales rep|seller"):
        return "sms_sales" if has("sale|seller|rep") else "sms_session"
    if has("email|broadcast|campaign|sms|push"):
        return _campaign_pattern(q)
    if has("responsib|roles?|duties|assigned"):
        return "roles"
    if has("sales rep|seller|sold|credit"):
        return "reported" if has("month|revenue|webinar|credit") else "sales"
    if has("present|speaker|host"):
        return "presenters"
    if has("target|pitch"):
        return "targets"
    return ""


def _campaign_pattern(q: _Question) -> str:
    channel = "SMS" if "sms" in q.text else "Push" if "push" in q.text else "Email"
    if q.has("suppress|excluded"):
        return channel + "excluded"
    if q.has("target|audience|lists?"):
        return channel + "audience"
    if q.has("manag"):
        return channel + "manager"
    if q.has("broadcast|sent|sends?"):
        return channel + "broadcast"
    if q.has("who|worked|staff|employees?|team") or q.person:
        return channel + "team"
    return channel + "all"
