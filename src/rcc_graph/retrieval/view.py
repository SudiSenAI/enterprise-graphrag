"""Shape results for people: readable paths, and a link to the source cell behind every edge."""

from __future__ import annotations

from typing import Any

from rcc_graph.ingest.catalog import Catalog
from rcc_graph.retrieval.revision import PathRow, Revision


class ResultView:
    def __init__(self, catalog: Catalog) -> None:
        self._catalog = catalog

    def evidence(self, revision: Revision, ref: str) -> dict[str, str]:
        tab = revision.graph.tabs.get(ref.split(".R")[0])
        if not tab:
            return {"ref": ref}
        return {
            "ref": ref,
            "workbook": self._catalog.books[tab["book"]].name,
            "tab": tab["name"],
            "url": self._catalog.source_url(revision.graph.tabs, ref),
        }

    def path(self, revision: Revision, row: PathRow) -> dict[str, Any]:
        graph = revision.graph
        ids, relations = row["ids"], row["rels"]
        text = graph.nodes[ids[0]]["name"]
        steps = []
        for a, b, relation, ref in zip(ids, ids[1:], relations, row["refs"], strict=False):
            forward = (a, relation, b) in graph.edges
            text += (f" —{relation}→ " if forward else f" ←{relation}— ") + graph.nodes[b]["name"]
            source, target = (a, b) if forward else (b, a)
            steps.append({"from": source, "relation": relation, "to": target, "evidence": self.evidence(revision, ref)})
        nodes = [{key: graph.nodes[uid][key] for key in ("id", "kind", "name")} for uid in ids]
        return {"text": text, "nodes": nodes, "steps": steps}
