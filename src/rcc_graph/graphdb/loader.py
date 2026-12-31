"""Stage a graph revision beside the active one. Every write is a MERGE, so a rerun resumes."""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any

from rcc_graph.batching import batches
from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.core.ontology import KINDS, NAMESPACE, RULES
from rcc_graph.graphdb.client import GraphClient
from rcc_graph.models import EMBEDDING_DIMENSIONS

log = logging.getLogger(__name__)

VECTOR_INDEX = "rcc3_bge"
_NODE_BATCH = 750
_EDGE_BATCH = 1250


class StagingError(RuntimeError):
    """The revision in Neo4j does not match the snapshot. The active revision is unaffected."""


def ensure_schema(db: GraphClient) -> None:
    db.write("CREATE CONSTRAINT rcc3_uid IF NOT EXISTS FOR (x:RCCEntity) REQUIRE x.uid IS UNIQUE")
    db.write("CREATE INDEX rcc3_build IF NOT EXISTS FOR (x:RCCEntity) ON (x.build)")
    db.write("CREATE INDEX rcc3_name IF NOT EXISTS FOR (x:RCCEntity) ON (x.name)")
    db.write(
        f"CREATE VECTOR INDEX {VECTOR_INDEX} IF NOT EXISTS FOR (x:RCCEntity) ON (x.embedding) "
        f"OPTIONS {{indexConfig: {{`vector.dimensions`: {EMBEDDING_DIMENSIONS}, "
        "`vector.similarity_function`: 'cosine'}}"
    )


def revision_counts(db: GraphClient, build: str) -> tuple[int, int]:
    row = db.read(
        """MATCH (x:RCCEntity {build: $build}) OPTIONAL MATCH (x)-[e]->(:RCCEntity {build: $build})
           RETURN count(DISTINCT x) AS nodes, count(e) AS edges""",
        build=build,
    )[0]
    return row["nodes"], row["edges"]


def node_count(db: GraphClient, build: str) -> int:
    """Index-only check that a revision is present; cheap enough to poll."""
    count: int = db.read("MATCH (x:RCCEntity {build: $build}) RETURN count(x) AS n", build=build)[0]["n"]
    return count


def stage_graph(db: GraphClient, graph: KnowledgeGraph, build: str) -> None:
    """Write all nodes and edges under ``build`` and verify the counts."""
    # Labels and relation types are interpolated into Cypher, so they must come from the ontology.
    kinds = {node["kind"] for node in graph.nodes.values()}
    relations = {edge["rel"] for edge in graph.edges.values()}
    if not kinds <= KINDS or not relations <= RULES.keys():
        raise ValueError("Graph uses labels or relations outside the ontology")

    ensure_schema(db)
    expected = (len(graph.nodes), len(graph.edges))
    if revision_counts(db, build) == expected:
        log.info("revision already staged", extra={"build": build})
        return

    by_kind: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for node in graph.nodes.values():
        by_kind[node["kind"]].append(node)
    for kind, nodes in by_kind.items():
        for part in batches(nodes, _NODE_BATCH):
            db.write(
                f"UNWIND $rows AS row MERGE (x:RCCEntity {{uid: row.uid}}) SET x:`{kind}`, x += row",
                rows=[_node_row(node, build) for node in part],
            )
    log.info("nodes staged", extra={"build": build, "nodes": len(graph.nodes)})

    by_relation: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for edge in graph.edges.values():
        by_relation[edge["rel"]].append(edge)
    for relation, edges in by_relation.items():
        for batch in batches(edges, _EDGE_BATCH):
            db.write(
                "UNWIND $rows AS row MATCH (a:RCCEntity {uid: $prefix + row.a}) "
                "MATCH (b:RCCEntity {uid: $prefix + row.b}) "
                f"MERGE (a)-[e:`{relation}`]->(b) SET e.ref = row.ref, e.method = row.method, e.quote = row.quote",
                rows=batch,
                prefix=build + "|",
            )
    actual = revision_counts(db, build)
    if actual != expected:
        raise StagingError(f"Expected {expected} nodes and edges, found {actual}")
    log.info("revision staged", extra={"build": build, "nodes": actual[0], "edges": actual[1]})


def _node_row(node: dict[str, Any], build: str) -> dict[str, Any]:
    return {
        **node["props"],
        "id": node["id"],
        "uid": f"{build}|{node['id']}",
        "kind": node["kind"],
        "name": node["name"],
        "ref": node["ref"],
        "domain": node["domain"],
        "build": build,
    }


def verify_monthly_totals(db: GraphClient, graph: KnowledgeGraph, build: str) -> None:
    """MonthlyRevenue nodes in Neo4j must equal the sum of the selected sessions."""
    expected: dict[tuple[str, str], int] = defaultdict(int)
    for row in graph.resolved:
        expected[row["product"], row["day"][:7]] += row["amount_cents"]
    stored = db.read(
        "MATCH (m:MonthlyRevenue:RCCEntity {build: $build}) "
        "RETURN m.product AS product, m.month AS month, m.latestCents AS cents",
        build=build,
    )
    if {(r["product"], r["month"]): r["cents"] for r in stored} != dict(expected):
        raise StagingError("Monthly revenue in Neo4j does not equal the selected sessions")


def set_active(db: GraphClient, build: str) -> None:
    """Pointer for Neo4j Browser users. The query API follows the pointer in object storage."""
    db.write(
        "MERGE (s:RCCGraph {name: $namespace}) SET s.active = $build, s.updated = datetime()",
        namespace=NAMESPACE,
        build=build,
    )


def prune_revisions(db: GraphClient, keep: set[str]) -> list[str]:
    """Delete every staged revision except ``keep``, in small transactions."""
    builds = {row["build"] for row in db.read("MATCH (x:RCCEntity) RETURN DISTINCT x.build AS build")}
    removed = sorted(builds - keep)
    for build in removed:
        db.run_in_batches(
            "MATCH (x:RCCEntity {build: $build}) CALL (x) { DETACH DELETE x } IN TRANSACTIONS OF 2000 ROWS",
            build=build,
        )
        log.info("revision pruned from neo4j", extra={"build": build})
    return removed
