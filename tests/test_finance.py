from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.core.text import cents, day, minute, money, safe
from rcc_graph.finance.calculator import Calculation, calculate
from rcc_graph.finance.resolve import resolve_finance
from rcc_graph.ingest.adapters.sessions import add_session
from rcc_graph.ingest.context import IngestContext, Pseudonymizer, SessionCheck


def resolve_one(primary=None, estimate=None, *, matched=False, recalculated=None, copy=None) -> tuple[int, bool]:
    """One session on 2026-02-02 with the given amounts per source, in cents."""
    ctx = IngestContext(graph=KnowledgeGraph(), pseudonyms=Pseudonymizer("k"))
    graph = ctx.graph
    graph.ref = "B01.T001"
    graph.tab = graph.node("Worksheet", "Example", key=graph.ref)
    on = "2026-02-02"
    webinar = add_session(graph, "DIT", on, "12:00")
    graph.ref = "B01.T001.R2"
    if matched:
        ctx.attribution[on, "1", "example"] = [(primary, "sale", graph.ref)]
        ctx.checks.append(SessionCheck(on, "1", "example", primary, graph.ref, webinar))
    for basis, amount in (
        ("reported_gross", primary),
        ("tracking_total", estimate),
        ("recomputed_gross", recalculated),
        ("gross_copy", copy),
    ):
        if amount is not None:
            graph.metric(basis, "DIT", on, webinar, amount)
    resolve_finance(ctx)
    (row,) = graph.resolved
    return row["amount_cents"], row["provisional"]


@pytest.mark.parametrize(
    ("sources", "expected"),
    [
        ({"primary": 0, "estimate": 10000}, (10000, True)),
        ({"primary": 0, "estimate": 10000, "recalculated": 9500}, (9500, True)),
        ({"primary": 9500, "estimate": 10000, "matched": True, "copy": 9500}, (9500, False)),
        ({"primary": 0, "estimate": 10000, "matched": True}, (0, False)),
        ({"copy": 12100}, (12100, True)),
    ],
    ids=["unsupported zero", "ledger beats estimate", "final report", "supported zero stays", "copy only"],
)
def test_late_sales_policy(sources: dict, expected: tuple[int, bool]):
    """The cases from the notebook's own test cell."""
    assert resolve_one(**sources) == expected


def test_amounts_are_exact_cents():
    assert cents("($1,200.40)") == -120040
    assert cents(0.285) == 29
    assert cents("") is None
    assert cents("n/a") is None
    assert cents(True) is None
    assert money(-120040) == "$-1,200.40"


@pytest.mark.parametrize(
    ("raw", "expected"), [("8:15 AM", "08:15"), ("3:30 PM ET", "15:30"), ("9AM", "09:00"), ("late", "")]
)
def test_times(raw: str, expected: str):
    assert minute(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"), [("01/07/2026", "2026-01-07"), ("Jan 7, 2026", "2026-01-07"), ("1999-01-01", "")]
)
def test_dates(raw: str, expected: str):
    assert day(raw) == expected


def test_contact_details_and_credentials_are_masked():
    text = safe("Write bob@example.com, call 555-123-4567, see https://x.io/a, password: hunter2")
    assert text == "Write [redacted] call [redacted], see [redacted] [redacted]"


def test_roi_is_withheld_when_dates_are_missing(synthetic_graph):
    result = calculate(synthetic_graph, Calculation(metric="ytd_return", as_of=date(2026, 1, 3)))
    returns = result["returns"]
    assert returns["roi_ytd"] is None
    assert (returns["matched_days"], returns["expected_days"]) == (1, 3)
    assert returns["matched_roi"] == "25.00%"
    assert any(w.startswith("Missing net revenue on 1 of 3") for w in returns["warnings"])


def test_roi_and_growth_with_full_coverage(synthetic_graph):
    result = calculate(synthetic_graph, Calculation(metric="ytd_return", as_of=date(2026, 1, 1)))
    assert result["returns"]["roi_ytd"] == "25.00%"
    assert result["returns"]["gross_growth_ytd"] is None


def test_leap_day_compares_with_february_28(synthetic_graph):
    result = calculate(synthetic_graph, Calculation(metric="ytd_return", as_of=date(2028, 2, 29)))
    assert result["returns"]["prior_window_end"] == "2027-02-28"


def test_months_must_be_in_order():
    with pytest.raises(ValidationError, match="chronological"):
        Calculation(start_month=5, end_month=3, as_of=date(2026, 12, 1))
