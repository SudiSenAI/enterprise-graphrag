"""Turn graph nodes into the text that is embedded."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from typing import Literal

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.core.ontology import CAMPAIGN_KINDS, CORE_LABELS

EmbedScope = Literal["Entities", "Entities + blocks", "Extended"]

_STRUCTURAL = {"CONTAINS", "HAS_TAB", "HAS_BLOCK", "INCLUDES", "IN_MONTH"}
_EXTENDED = {*CAMPAIGN_KINDS, "Webinar", "Article", "Creative"}


def describe_nodes(graph: KnowledgeGraph, scope: EmbedScope) -> Iterator[tuple[str, str]]:
    """Yield (node ID, text): label, name, up to four named neighbours, then properties."""
    neighbours: dict[str, list[str]] = defaultdict(list)
    for a, relation, b in graph.edges:
        if relation in _STRUCTURAL:
            continue
        for uid, other in ((a, b), (b, a)):
            if len(neighbours[uid]) < 4 and graph.nodes[other]["kind"] in CORE_LABELS:
                phrase = f"{relation.lower().replace('_', ' ')} {graph.nodes[other]['name']}"
                if phrase not in neighbours[uid]:
                    neighbours[uid].append(phrase)
    for uid, node in graph.nodes.items():
        if _in_scope(node["kind"], node["ref"], scope):
            values = [str(value) for value in node["props"].values()]
            yield uid, " | ".join([node["kind"], node["name"], *neighbours[uid], *values])


def _in_scope(kind: str, ref: str, scope: EmbedScope) -> bool:
    if kind in CORE_LABELS:
        return True
    if kind == "SourceBlock":
        return scope != "Entities" or ref.startswith("PDF.")
    return scope == "Extended" and kind in _EXTENDED
