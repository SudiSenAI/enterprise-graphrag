"""One immutable graph revision with the lookup structures that question answering needs."""

from __future__ import annotations

import re
from collections import defaultdict, deque
from collections.abc import Iterable
from datetime import date
from functools import cached_property
from typing import Any, NamedTuple

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.core.text import norm
from rcc_graph.extraction.claims import span

PathRow = dict[str, Any]

# Structural or hub edges that would connect almost anything to anything.
_NOT_TRAVERSED = {
    "INCLUDES", "HAS_TAB", "HAS_BLOCK", "CONTAINS", "IN_MONTH", "ROLLS_UP_TO", "RESPONSIBLE_FOR",
}  # fmt: skip
_MAX_VISITS = 30_000
_MAX_HOPS = 4


class Passage(NamedTuple):
    ref: str
    text: str
    lowered: str


class Revision:
    """Read-only after construction, so request threads share it without locks."""

    def __init__(self, version: str, reference_date: date, graph: KnowledgeGraph) -> None:
        self.version = version
        self.reference_date = reference_date
        self.graph = graph
        self._names: dict[tuple[str, str], set[str]] = defaultdict(set)
        self._ids_by_name: dict[tuple[str, str], list[str]] = defaultdict(list)
        for uid, node in graph.nodes.items():
            self._names[node["domain"], node["kind"]].add(node["name"])
            self._ids_by_name[node["domain"], norm(node["name"])].append(uid)
        self._recognizable: dict[tuple[str, tuple[str, ...]], list[str]] = {}
        for domain in ("Company", "Aurora"):
            for kinds in (("Product",), ("Employee", "Presenter")):
                self._recognizable[domain, kinds] = _longest_first(
                    name for kind in kinds for name in self._names[domain, kind]
                )
        # Build now: the first request should not pay for it.
        _ = self._adjacency, self._passages

    # --- names in questions ---

    def product_in(self, question: str, domain: str) -> str:
        return self._recognize(question, domain, ("Product",))

    def person_in(self, question: str, domain: str) -> str:
        return self._recognize(question, domain, ("Employee", "Presenter"))

    def _recognize(self, question: str, domain: str, kinds: tuple[str, ...]) -> str:
        """The longest known name that appears in the question."""
        return next((name for name in self._recognizable[domain, kinds] if span(name, question)), "")

    # --- paths between two names ---

    @cached_property
    def _adjacency(self) -> dict[str, list[tuple[str, str, str]]]:
        adjacency: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
        for (a, relation, b), edge in self.graph.edges.items():
            if relation not in _NOT_TRAVERSED:
                adjacency[a].append((b, relation, edge["ref"]))
                adjacency[b].append((a, relation, edge["ref"]))
        return dict(adjacency)

    def paths_between(
        self, left: str, right: str, domain: str = "Company", hops: int = _MAX_HOPS, limit: int = 6
    ) -> list[PathRow]:
        """Breadth-first search over business edges. Runs in memory, bounded by visits and hops."""
        roots = self._ids_by_name.get((domain, norm(left)), [])
        goals = set(self._ids_by_name.get((domain, norm(right)), []))
        if not roots or not goals:
            return []
        queue: deque[tuple[str, list[str], list[str], list[str]]] = deque((root, [root], [], []) for root in roots)
        seen = set(roots)
        found: list[PathRow] = []
        visits = 0
        while queue and visits < _MAX_VISITS:
            node, ids, rels, refs = queue.popleft()
            visits += 1
            if len(rels) >= min(_MAX_HOPS, hops):
                continue
            for other, relation, ref in self._adjacency.get(node, []):
                if other in goals and other not in ids:
                    found.append({"ids": [*ids, other], "rels": [*rels, relation], "refs": [*refs, ref]})
                    if len(found) >= limit:
                        return found
                elif other not in seen:
                    seen.add(other)
                    queue.append((other, [*ids, other], [*rels, relation], [*refs, ref]))
        return found

    # --- lexical search over source rows ---

    @cached_property
    def _passages(self) -> dict[str, list[Passage]]:
        passages: dict[str, list[Passage]] = {"Company": [], "Aurora": []}
        for node in self.graph.nodes.values():
            if node["kind"] != "SourceBlock":
                continue
            for line in str(node["props"].get("excerpt", "")).splitlines():
                ref = node["ref"]
                if ref.startswith("B") and re.match(r"^\d+ ", line):
                    ref = f"{ref.split('.R')[0]}.R{line.split()[0]}"
                passages[node["domain"]].append(Passage(ref, line[:380], line.lower()))
        return passages

    def matching_rows(self, terms: set[str], domain: str, limit: int) -> list[Passage]:
        """Source rows that contain at least half of the terms, best match first."""
        needed = max(1, -(-len(terms) // 2))
        scored = []
        for passage in self._passages[domain]:
            score = sum(1 for term in terms if term in passage.lowered)
            if score >= needed:
                scored.append((score, passage))
        scored.sort(key=lambda item: -item[0])
        return [passage for _, passage in scored[:limit]]


def _longest_first(names: Iterable[str]) -> list[str]:
    """Candidate names for matching, longest first.

    A stray "DIT?" cell in the schedule is a Product node of its own. Left in, it would
    capture every question that ends in "... DIT?", so a name that only adds sentence
    punctuation to another known name is not matched. The node itself stays in the graph.
    """
    known = {name for name in names if len(name) >= 2}
    usable = {name for name in known if not (name[-1] in "?!" and name.rstrip("?! ") in known)}
    return sorted(usable, key=lambda name: (-len(name), name))
