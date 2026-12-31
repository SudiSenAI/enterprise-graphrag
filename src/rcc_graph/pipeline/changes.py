"""Compare a candidate with the live revision before it may replace it."""

from __future__ import annotations

from typing import Any

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.storage.revisions import ActivePointer
from rcc_graph.storage.snapshots import InvalidGraph

_COMPARED = ("basis", "amount_cents", "provisional")


def session_changes(previous: KnowledgeGraph, candidate: KnowledgeGraph) -> list[dict[str, Any]]:
    """Sessions that were added, removed, or whose selected amount or source changed."""
    old = {row["event_key"]: row for row in previous.resolved}
    new = {row["event_key"]: row for row in candidate.resolved}
    changes = []
    for event in sorted(old.keys() | new.keys()):
        before, after = old.get(event, {}), new.get(event, {})
        if any(before.get(name) != after.get(name) for name in _COMPARED):
            node = candidate.nodes.get(event) or previous.nodes[event]
            changes.append(
                {
                    "session": node["name"],
                    "before_cents": before.get("amount_cents"),
                    "after_cents": after.get("amount_cents"),
                    "before_basis": before.get("basis"),
                    "after_basis": after.get("basis"),
                    "ref": after.get("evidence") or before.get("evidence"),
                }
            )
    return changes


def guard_against_shrink(active: ActivePointer, candidate: KnowledgeGraph, limit_percent: float) -> None:
    """A sudden loss of records usually means a renamed tab or header, not a real change."""
    for name, before, after in (
        ("nodes", active.nodes, len(candidate.nodes)),
        ("edges", active.edges, len(candidate.edges)),
        ("tabs", active.tabs, len(candidate.tabs)),
    ):
        if before and (before - after) * 100 / before > limit_percent:
            raise InvalidGraph(
                f"Candidate has {after:,} {name}; the live revision has {before:,}. Refusing a drop of more than "
                f"{limit_percent:g}%. If this is expected, raise RCC_MAX_SHRINK_PERCENT for one run."
            )
