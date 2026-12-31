"""Portable graph snapshot: a ZIP of JSON lines, format-compatible with the notebook (schema 3).

It never contains credentials, the customer key, or raw customer identifiers.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import datetime
from typing import Any

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.core.ontology import KINDS, NAMESPACE, SNAPSHOT_SCHEMA, is_legal
from rcc_graph.core.records import GraphNode, Link, Metric, TabRecord

_MAX_UNPACKED_BYTES = 650_000_000
_EMAIL = re.compile(r"\b[\w.%+-]+@[\w.-]+\.[a-zA-Z]{2,}\b")
_README = (
    "RCC private graph snapshot. Inputs and selected records use integer cents. Only selected records contribute "
    "to the combined webinar view. The source locator B01.T001.R3 is workbook 1, tab 1, row 3; tabs.jsonl holds "
    "the names. Customer names and addresses are omitted. Confidential internal records and staff labels remain."
)


class InvalidGraph(ValueError):
    """The graph breaks an invariant and must not be published."""


def graph_version(graph: KnowledgeGraph) -> str:
    """Content hash of nodes and edges. Identical graphs share a version, so publishing is idempotent."""
    digest = hashlib.sha256(NAMESPACE.encode())
    collections: tuple[dict[Any, dict[str, Any]], ...] = (graph.nodes, graph.edges)
    for collection in collections:
        for key in sorted(collection):
            digest.update(
                json.dumps(collection[key], sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
            )
    return digest.hexdigest()[:20]


def dump_snapshot(graph: KnowledgeGraph) -> bytes:
    if not graph.snapshot_date:
        raise InvalidGraph("Snapshot date is not set")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as archive:

        def write(name: str, items: Iterable[dict[str, Any]]) -> None:
            with archive.open(f"{name}.jsonl", "w") as out:
                for item in items:
                    line = json.dumps(item, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
                    out.write(line.encode() + b"\n")

        write("nodes", graph.nodes.values())
        write("relationships", graph.edges.values())
        write("tabs", graph.tabs.values())
        write("inputs", graph.measures)
        write("selected", graph.resolved)
        write("review", graph.conflicts)
        manifest = {
            "schema": SNAPSHOT_SCHEMA,
            "nodes": len(graph.nodes),
            "edges": len(graph.edges),
            "tabs": len(graph.tabs),
            "latest": graph.latest,
            "logs": dict(graph.logs),
            "data_date": graph.snapshot_date,
            "created": datetime.now().isoformat(timespec="seconds"),
            "model": graph.extraction_models,
        }
        archive.writestr("manifest.json", json.dumps(manifest, indent=2))
        archive.writestr("README.txt", _README)
    return buffer.getvalue()


def load_snapshot(raw: bytes) -> KnowledgeGraph:
    """Rebuild a graph, re-validating every record and every edge against the ontology."""
    graph = KnowledgeGraph()
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > _MAX_UNPACKED_BYTES:
            raise InvalidGraph("Unexpected snapshot size")
        manifest = json.loads(archive.read("manifest.json"))
        if manifest["schema"] != SNAPSHOT_SCHEMA:
            raise InvalidGraph(f"Unsupported snapshot schema {manifest['schema']}")

        def read(name: str) -> Iterator[dict[str, Any]]:
            with archive.open(f"{name}.jsonl") as stream:
                for line in stream:
                    yield json.loads(line)

        for item in read("nodes"):
            node = GraphNode.model_validate(item).model_dump()
            graph.nodes[node["id"]] = node
        for item in read("relationships"):
            link = Link.model_validate(item)
            graph.ref = link.ref
            graph.edge(link.a, link.rel, link.b, link.method, link.quote)
        for item in read("tabs"):
            tab = TabRecord.model_validate(item)
            graph.tabs[tab.locator] = tab.model_dump()
        graph.measures = [Metric.model_validate(item).model_dump(mode="json") for item in read("inputs")]
        for item in read("selected"):
            choice = {"provisional": item.pop("provisional"), "selection": item.pop("selection")}
            graph.resolved.append({**Metric.model_validate(item).model_dump(mode="json"), **choice})
        graph.conflicts = list(read("review"))

    graph.latest = manifest["latest"]
    graph.logs = Counter(manifest["logs"])
    graph.extraction_models = manifest["model"]
    graph.snapshot_date = manifest.get("data_date", manifest["created"][:10])
    counts = (len(graph.nodes), len(graph.edges), len(graph.tabs))
    if counts != (manifest["nodes"], manifest["edges"], manifest["tabs"]):
        raise InvalidGraph("Incomplete snapshot")
    return graph


def validate_graph(graph: KnowledgeGraph) -> None:
    """Invariants that must hold before a graph may leave the pipeline."""
    unknown = {n["kind"] for n in graph.nodes.values()} - KINDS
    if unknown:
        raise InvalidGraph(f"Unknown labels {sorted(unknown)}")
    for a, relation, b in graph.edges:
        source, target = graph.nodes[a], graph.nodes[b]
        if not is_legal(source["kind"], relation, target["kind"]) or source["domain"] != target["domain"]:
            raise InvalidGraph(f"Illegal edge {source['kind']} {relation} {target['kind']}")
    if len({row["event_key"] for row in graph.resolved}) != len(graph.resolved):
        raise InvalidGraph("A session was selected more than once")
    monthly = sum(n["props"]["latestCents"] for n in graph.nodes.values() if n["kind"] == "MonthlyRevenue")
    if monthly != sum(row["amount_cents"] for row in graph.resolved):
        raise InvalidGraph("Monthly totals do not equal the selected sessions")
    leaked = next((n["ref"] for n in graph.nodes.values() if _EMAIL.search(str(n))), None)
    if leaked:
        raise InvalidGraph(f"An email address reached the graph at {leaked}")
