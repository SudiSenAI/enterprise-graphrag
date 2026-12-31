"""In-memory knowledge graph used by the pipeline and by the query service."""

from __future__ import annotations

from collections import Counter
from typing import Any

from rcc_graph.core.ontology import is_legal
from rcc_graph.core.records import Domain, GraphNode, Link, Metric
from rcc_graph.core.text import REDACTED, clean, hashid, norm, safe

EdgeKey = tuple[str, str, str]


class KnowledgeGraph:
    """Nodes keyed by (domain, kind, business key); edges keyed by (source, relation, target).

    ``domain``, ``ref`` and ``tab`` are a cursor: adapters move it as they walk the
    source rows and each new node or edge is stamped with the current position.
    The first observation of an entity wins, so ingestion order is significant.
    """

    def __init__(self) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}
        self.edges: dict[EdgeKey, dict[str, Any]] = {}
        self.tabs: dict[str, dict[str, Any]] = {}
        self.measures: list[dict[str, Any]] = []
        self.resolved: list[dict[str, Any]] = []
        self.conflicts: list[dict[str, Any]] = []
        self.jobs: list[dict[str, Any]] = []
        self.logs: Counter[str] = Counter()
        self.latest: dict[str, str] = {}
        self.snapshot_date = ""
        self.extraction_models = ""

        self.domain: Domain = "Company"
        self.ref = ""
        self.tab = ""

    def node(self, kind: str, name: Any, key: Any = None, **props: Any) -> str:
        """Return the node ID, creating the node on first sight. Returns "" for an unusable name."""
        label = clean(name)[:250]
        if not label or label == REDACTED:
            return ""
        uid = hashid(self.domain, kind, norm(key or label))
        if uid not in self.nodes:
            attributes = {k: v for k, v in props.items() if v not in (None, "")}
            self.nodes[uid] = GraphNode(
                id=uid, kind=kind, name=label, domain=self.domain, ref=self.ref, props=attributes
            ).model_dump()
        return uid

    def edge(self, a: str, rel: str, b: str, method: str = "column", quote: str = "") -> None:
        if not a or not b or a == b:
            return
        source, target = self.nodes[a], self.nodes[b]
        if not is_legal(source["kind"], rel, target["kind"]) or source["domain"] != target["domain"]:
            raise ValueError(f"Invalid edge {source['kind']} {rel} {target['kind']}")
        key = (a, rel, b)
        if key not in self.edges:
            self.edges[key] = Link.model_validate(
                {"a": a, "rel": rel, "b": b, "ref": self.ref, "method": method, "quote": quote[:350]}
            ).model_dump()

    def source(self, kind: str, title: Any, key: Any = None, **props: Any) -> str:
        """Create a node that the current worksheet CONTAINS."""
        uid = self.node(kind, title, key or self.ref, **props)
        self.edge(self.tab, "CONTAINS", uid)
        return uid

    def metric(self, basis: str, product: str, day: str, event_key: str, amount: int | None) -> None:
        if not product or not day or amount is None:
            self.logs["rejected_metric"] += 1
            return
        record = Metric.model_validate(
            {
                "basis": basis,
                "product": product,
                "day": day,
                "event_key": event_key,
                "amount_cents": amount,
                "evidence": self.ref,
            }
        )
        self.measures.append(record.model_dump(mode="json"))

    def task(self, kind: str, source: str, text: Any) -> None:
        """Queue free text for claim extraction. Text with masked content is never queued."""
        passage = safe(text, 1400)
        if source and len(passage) > 5 and REDACTED not in passage and not passage.startswith("="):
            self.jobs.append({"kind": kind, "source": source, "text": passage, "ref": self.ref, "domain": self.domain})
