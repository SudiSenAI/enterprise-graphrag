"""Write embeddings and search them."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from rcc_graph.batching import batches
from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.embedding import PassageEncoder, Vector
from rcc_graph.embedding.descriptions import EmbedScope, describe_nodes
from rcc_graph.graphdb.client import GraphClient
from rcc_graph.graphdb.loader import VECTOR_INDEX, StagingError

log = logging.getLogger(__name__)
_MAX_POOL = 2000


def index_embeddings(
    db: GraphClient, graph: KnowledgeGraph, build: str, scope: EmbedScope, encoder: PassageEncoder
) -> None:
    """Embed nodes that have no vector yet, so an interrupted run continues where it stopped."""
    rows = db.read("MATCH (n:RCCEntity {build: $build}) WHERE n.embedding IS NOT NULL RETURN n.id AS id", build=build)
    done = {row["id"] for row in rows}
    pending = [(uid, text) for uid, text in describe_nodes(graph, scope) if uid not in done]
    written = 0
    # An empty encode() call would still load the model, so skip it when everything is reused.
    for part in batches(encoder.encode(pending) if pending else (), 100):
        written += db.write(
            "UNWIND $rows AS row MATCH (n:RCCEntity {uid: row.uid}) SET n.embedding = row.vector RETURN count(n) AS n",
            rows=[{"uid": f"{build}|{uid}", "vector": vector} for uid, vector in part],
        )[0]["n"]
    if written != len(pending):
        raise StagingError(f"Embedded {written} of {len(pending)} nodes")
    log.info("embeddings written", extra={"build": build, "written": written, "reused": len(done)})
    wait_until_online(db)


def wait_until_online(db: GraphClient, timeout: float = 180.0, sleep: Callable[[float], None] = time.sleep) -> None:
    deadline = time.monotonic() + timeout
    while True:
        rows = db.read("SHOW VECTOR INDEXES YIELD name, state WHERE name = $name RETURN state", name=VECTOR_INDEX)
        if rows and rows[0]["state"] == "ONLINE":
            return
        if time.monotonic() > deadline:
            raise StagingError(f"Vector index {VECTOR_INDEX} is not online")
        sleep(2)


def similar(db: GraphClient, build: str, vector: Vector, domain: str, k: int) -> list[dict[str, Any]]:
    """Nearest nodes of one revision.

    The index spans all retained revisions and is filtered afterwards, so the candidate
    pool grows until this revision yields ``k`` results.
    """
    pool = max(120, k * 30)
    while True:
        rows = db.read(
            f"""CALL db.index.vector.queryNodes('{VECTOR_INDEX}', $pool, $vector) YIELD node, score
                WHERE node.build = $build AND node.domain = $domain
                RETURN node.id AS id, node.name AS name, node.kind AS kind, node.ref AS ref, score
                ORDER BY score DESC LIMIT $k""",
            pool=pool,
            vector=vector,
            build=build,
            domain=domain,
            k=k,
        )
        if len(rows) >= k or pool >= _MAX_POOL:
            return rows
        pool = min(pool * 4, _MAX_POOL)
