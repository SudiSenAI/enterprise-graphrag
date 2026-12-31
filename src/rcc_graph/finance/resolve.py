"""Choose exactly one amount per session and roll the choices up by product and month.

Precedence, highest first:
  1. a populated primary report;
  2. attributed ledger sales, when the report is missing or an unsupported zero;
  3. a non-zero imported copy of the report, when the report is missing;
  4. the tracking estimate.
Everything except (1) is provisional. A supported zero stays zero.
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from typing import Any

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.core.text import hashid, norm
from rcc_graph.ingest.adapters.entities import link_product
from rcc_graph.ingest.context import IngestContext

log = logging.getLogger(__name__)
Measure = dict[str, Any]


def resolve_finance(ctx: IngestContext) -> None:
    graph = ctx.graph
    graph.domain = "Company"
    disputed = _deduplicate(graph)

    by_basis: dict[str, dict[str, Measure]] = defaultdict(dict)
    graph.latest = {}
    for measure in graph.measures:
        basis = measure["basis"]
        by_basis[basis][measure["event_key"]] = measure
        graph.latest[basis] = max(graph.latest.get(basis, ""), measure["day"])
    # A formula can show zero simply because its inputs are behind; this is how far they reach.
    cutoff = max((key[0] for key, rows in ctx.attribution.items() if rows), default="")
    graph.latest["attribution_inputs"] = cutoff

    graph.resolved = _select(ctx, by_basis, disputed, cutoff)
    _add_monthly_nodes(graph)
    _add_daily_nodes(graph)
    log.info(
        "finance resolved",
        extra={"latest": graph.latest, "review": dict(Counter(c["reason"] for c in graph.conflicts))},
    )


def _deduplicate(graph: KnowledgeGraph) -> set[str]:
    """Keep one measure per (basis, event). Conflicting values within a basis reject both.

    Returns the sessions whose primary report disagrees with itself.
    """
    unique: dict[tuple[str, str], Measure] = {}
    rejected: set[tuple[str, str]] = set()
    for measure in graph.measures:
        key = (measure["basis"], measure["event_key"])
        first = unique.setdefault(key, measure)
        if first is measure:
            continue
        same = first["amount_cents"] == measure["amount_cents"]
        reason = "repeated session and value" if same else "disputed same-tier values"
        graph.conflicts.append({"reason": reason, "ref": first["evidence"], "other": measure["evidence"]})
        if not same:
            rejected.add(key)
    graph.measures = [measure for key, measure in unique.items() if key not in rejected]
    return {event for basis, event in rejected if basis == "reported_gross"}


def _select(
    ctx: IngestContext, by_basis: dict[str, dict[str, Measure]], disputed: set[str], cutoff: str
) -> list[Measure]:
    graph = ctx.graph
    reports, estimates = by_basis["reported_gross"], by_basis["tracking_total"]
    recomputed, copies = by_basis["recomputed_gross"], by_basis["gross_copy"]
    backed_by_sales = {c.webinar for c in ctx.checks if ctx.attribution.get((c.day, c.session, c.speaker))}

    selected: list[Measure] = []
    for event in sorted((reports.keys() | estimates.keys() | recomputed.keys() | copies.keys()) - disputed):
        report, estimate = reports.get(event), estimates.get(event)
        ledger, copy = recomputed.get(event), copies.get(event)
        _note_disagreements(graph, report, estimate, copy)

        # Sessions with different product codes or local times are never merged.
        unsupported_zero = bool(
            report
            and report["product"] == "DIT"
            and report["amount_cents"] == 0
            and (report["day"] > cutoff or (event not in backed_by_sales and estimate and estimate["amount_cents"] > 0))
        )
        if ledger and (not report or (report["amount_cents"] == 0 and ledger["amount_cents"] > 0)):
            choice, reason = ledger, "recalculated from attributed sales pending report"
        elif report and not unsupported_zero:
            choice, reason = report, "reported"
        elif not report and copy and copy["amount_cents"] != 0:
            choice, reason = copy, "imported gross pending primary report"
        elif estimate:
            choice = estimate
            reason = "tracker pending sales support" if unsupported_zero else "only tracker populated"
        else:
            graph.logs["unsupported zero after input cutoff"] += 1
            unverified = report or copy
            assert unverified is not None  # an event always has at least one measure
            graph.conflicts.append({"reason": "unverified zero beyond sales inputs", "ref": unverified["evidence"]})
            continue
        selected.append({**choice, "selection": reason, "provisional": choice is not report})
    selected.sort(key=lambda m: (m["day"], m["product"], m["event_key"]))
    return selected


def _note_disagreements(
    graph: KnowledgeGraph, report: Measure | None, estimate: Measure | None, copy: Measure | None
) -> None:
    if not report:
        return
    if copy and report["amount_cents"] == copy["amount_cents"]:
        graph.logs["identical DIT mirror sessions"] += 1
    elif copy:
        graph.conflicts.append(
            {
                "reason": "report vs imported copy",
                "ref": report["evidence"],
                "other": copy["evidence"],
                "day": report["day"],
                "reported": report["amount_cents"],
                "imported": copy["amount_cents"],
            }
        )
    if estimate and report["amount_cents"] != estimate["amount_cents"]:
        graph.conflicts.append(
            {
                "reason": "reported vs tracker",
                "ref": report["evidence"],
                "other": estimate["evidence"],
                "day": report["day"],
                "product": report["product"],
                "reported": report["amount_cents"],
                "estimated": estimate["amount_cents"],
            }
        )


def _tab_of(ref: str) -> str:
    return hashid("Company", "Worksheet", norm(ref.split(".R")[0]))


def _add_monthly_nodes(graph: KnowledgeGraph) -> None:
    groups: dict[tuple[str, str], list[Measure]] = defaultdict(list)
    for row in graph.resolved:
        groups[row["product"], row["day"][:7]].append(row)
    for (product, month), rows in groups.items():
        graph.ref = rows[0]["evidence"]
        reported = [r["amount_cents"] for r in rows if not r["provisional"]]
        provisional = [r["amount_cents"] for r in rows if r["provisional"]]
        monthly = graph.node(
            "MonthlyRevenue",
            f"{product} · {month}",
            product=product,
            month=month,
            reportedCents=sum(reported) if reported else None,
            provisionalCents=sum(provisional) if provisional else None,
            latestCents=sum(reported) + sum(provisional),
            reportedSessions=len(reported),
            estimatedSessions=len(provisional),
            currency="USD",
        )
        graph.edge(monthly, "IN_MONTH", graph.node("Month", month), "calculated")
        graph.edge(monthly, "FOR_PRODUCT", link_product(graph, product), "calculated")
        for row in rows:
            graph.ref = row["evidence"]
            graph.tab = _tab_of(graph.ref)
            revenue = graph.source(
                "ReportedRevenue",
                f"{product} · {row['day']}",
                key=row["event_key"],
                day=row["day"],
                basis=row["basis"],
                amountCents=row["amount_cents"],
                provisional=row["provisional"],
                selection=row["selection"],
                currency="USD",
            )
            graph.edge(revenue, "FOR_SESSION", row["event_key"])
            graph.edge(revenue, "FOR_PRODUCT", link_product(graph, product))
            graph.edge(revenue, "IN_MONTH", graph.node("Month", month))
            graph.edge(revenue, "ROLLS_UP_TO", monthly, "calculated")


def _add_daily_nodes(graph: KnowledgeGraph) -> None:
    kinds = {"daily_spend": "Spend", "external_net": "Performance"}
    for row in graph.measures:
        kind = kinds.get(row["basis"])
        if not kind:
            continue
        graph.ref = row["evidence"]
        graph.tab = _tab_of(graph.ref)
        node = graph.source(
            kind,
            f"DIT {row['basis']} {row['day']}",
            key=row["day"],
            amountCents=row["amount_cents"],
            day=row["day"],
            currency="USD",
        )
        graph.edge(node, "IN_MONTH", graph.node("Month", row["day"][:7]))
        graph.edge(node, "FOR_PRODUCT", link_product(graph, "DIT"))
