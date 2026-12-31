"""Deterministic webinar revenue, YTD return and growth. All amounts are integer cents."""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any, Literal

from pydantic import Field, model_validator

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.core.records import Record
from rcc_graph.core.text import norm, percent
from rcc_graph.ingest.vocabulary import product_code

Measure = dict[str, Any]


class Calculation(Record):
    metric: Literal["monthly_revenue", "ytd_revenue", "ytd_return"] = "monthly_revenue"
    product: str = Field(default="DIT", min_length=1, max_length=65)
    as_of: date
    start_month: int = Field(default=1, ge=1, le=12)
    end_month: int | None = Field(default=None, ge=1, le=12)

    @model_validator(mode="after")
    def _chronological(self) -> Calculation:
        if self.metric == "monthly_revenue" and self.start_month > (self.end_month or self.as_of.month):
            raise ValueError("Choose months in chronological order within one year.")
        return self


def revenue_bucket(rows: list[Measure]) -> dict[str, Any]:
    reported = [r["amount_cents"] for r in rows if not r["provisional"]]
    provisional = [r["amount_cents"] for r in rows if r["provisional"]]
    return {
        "reported_cents": sum(reported) if reported else None,
        "provisional_cents": sum(provisional) if provisional else None,
        "combined_cents": sum(reported + provisional) if rows else None,
        "reported_sessions": len(reported),
        "provisional_sessions": len(provisional),
        "last_reported": max((r["day"] for r in rows if not r["provisional"]), default=None),
        "last_available": max((r["day"] for r in rows), default=None),
    }


def calculate(graph: KnowledgeGraph, request: Calculation) -> dict[str, Any]:
    until = request.as_of
    product = "ALL" if norm(request.product) == "all" else product_code(request.product) or request.product.upper()
    by_month = request.metric == "monthly_revenue"
    first = request.start_month if by_month else 1
    last = (request.end_month or until.month) if by_month else until.month
    months = [f"{until.year}-{month:02}" for month in range(first, last + 1)]

    sessions = [
        r
        for r in graph.resolved
        if r["day"][:7] in months and r["day"] <= str(until) and product in ("ALL", r["product"])
    ]
    monthly = {month: revenue_bucket([r for r in sessions if r["day"][:7] == month]) for month in months}
    flags = []
    if not sessions:
        flags.append("No mapped webinar amounts for this product and time range.")
    if any(r["provisional"] for r in sessions):
        flags.append("Combined includes estimates. Reported gross excludes them.")
    if product == "ALL":
        flags.append("All mapped webinars only. Reported and estimated product coverage differs.")
    gaps = [month for month, bucket in monthly.items() if not bucket["reported_sessions"]]
    if gaps:
        flags.append(f"No reported sessions for {', '.join(gaps)}.")
    result: dict[str, Any] = {
        "metric": request.metric,
        "product": product,
        "as_of": str(until),
        "currency": "USD",
        "months": monthly,
        "total": revenue_bucket(sessions),
        "sessions": sessions,
        "flags": flags,
    }
    if request.metric == "ytd_return":
        result["returns"] = _ytd_returns(graph, product, until, sessions)
    return result


def _ytd_returns(graph: KnowledgeGraph, product: str, until: date, current: list[Measure]) -> dict[str, Any]:
    """Growth and ROI. A full-period figure is withheld unless every input date is covered."""
    prior_end = _same_day_last_year(until)
    prior_start = prior_end.replace(month=1, day=1)
    previous = [
        r for r in graph.resolved if product in ("ALL", r["product"]) and str(prior_start) <= r["day"] <= str(prior_end)
    ]
    now, before = revenue_bucket(current), revenue_bucket(previous)
    warnings: list[str] = []
    growth = None
    if not before["reported_cents"] or not _fully_reported(previous, prior_end):
        warnings.append(f"No complete comparable reported gross through {prior_end}. No year-over-year gross growth.")
    elif not _fully_reported(current, until) or {r["product"] for r in current} != {r["product"] for r in previous}:
        warnings.append("Current and prior reported sessions lack comparable product or date coverage.")
    else:
        growth = percent(now["reported_cents"] - before["reported_cents"], before["reported_cents"])

    result: dict[str, Any] = {
        "gross_growth_ytd": growth,
        "prior_window_end": str(prior_end),
        "prior_reported_cents": before["reported_cents"],
        "roi_ytd": None,
        "source_ratio_ytd": None,
        "warnings": warnings,
    }
    if product != "DIT":
        warnings.append("Daily net and spend are mapped to DIT only. ROI unavailable for this scope.")
        return result
    result.update(_return_on_spend(graph, product, until, warnings))
    return result


def _return_on_spend(graph: KnowledgeGraph, product: str, until: date, warnings: list[str]) -> dict[str, Any]:
    start = until.replace(month=1, day=1)
    dates = [str(start + timedelta(days=offset)) for offset in range((until - start).days + 1)]
    daily = {
        basis: {
            m["day"]: m
            for m in graph.measures
            if m["basis"] == basis and m["product"] == product and str(start) <= m["day"] <= str(until)
        }
        for basis in ("external_net", "daily_spend")
    }
    net, spend = daily["external_net"], daily["daily_spend"]
    matched = sorted(net.keys() & spend.keys())
    missing = {basis: sorted(set(dates) - found.keys()) for basis, found in daily.items()}
    for basis, label in (("external_net", "net revenue"), ("daily_spend", "daily spend")):
        gaps = missing[basis]
        if gaps:
            where = f"First gap {gaps[0]}, last gap {gaps[-1]}." if len(gaps) > 1 else f"Gap on {gaps[0]}."
            warnings.append(f"Missing {label} on {len(gaps)} of {len(dates)} dates. {where}")

    net_cents = sum(net[d]["amount_cents"] for d in matched)
    spend_cents = sum(spend[d]["amount_cents"] for d in matched)
    if spend_cents <= 0:
        warnings.append("No positive matched spend denominator.")
    roi, ratio = percent(net_cents - spend_cents, spend_cents), percent(net_cents, spend_cents)
    complete = len(matched) == len(dates)
    return {
        "roi_ytd": roi if complete else None,
        "source_ratio_ytd": ratio if complete else None,
        "matched_days": len(matched),
        "expected_days": len(dates),
        "matched_net_cents": net_cents if matched else None,
        "matched_spend_cents": spend_cents if matched else None,
        "matched_roi": roi,
        "matched_sheet_ratio": ratio,
        "missing_dates": missing,
        "daily_evidence": {basis: {d: row["evidence"] for d, row in found.items()} for basis, found in daily.items()},
    }


def _same_day_last_year(on: date) -> date:
    year = on.year - 1
    return on.replace(year=year, day=min(on.day, calendar.monthrange(year, on.month)[1]))


def _fully_reported(rows: list[Measure], until: date) -> bool:
    return (
        bool(rows)
        and not any(r["provisional"] for r in rows)
        and max(r["day"] for r in rows) == str(until)
        and {int(r["day"][5:7]) for r in rows} == set(range(1, until.month + 1))
    )
