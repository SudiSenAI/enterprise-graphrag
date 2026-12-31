from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from rcc_graph.config import Neo4jSettings, Settings
from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.extraction.claims import enrich
from rcc_graph.finance.resolve import resolve_finance
from rcc_graph.graphdb.client import GraphClient
from rcc_graph.ingest.assemble import assemble
from rcc_graph.ingest.catalog import load_catalog
from rcc_graph.ingest.context import Pseudonymizer
from tests.support.workbooks import CANNED_CLAIMS, CUSTOMER_KEY, synthetic_workbooks

GOLDEN = Path(__file__).parent / "golden"


class MemoryCache(dict[str, Any]):
    def put(self, key: str, claim: dict[str, Any]) -> None:
        self[key] = claim


def build_synthetic() -> KnowledgeGraph:
    books = synthetic_workbooks()
    ctx = assemble(load_catalog(), books.__getitem__, Pseudonymizer(CUSTOMER_KEY))
    resolve_finance(ctx)
    graph = ctx.graph
    graph.snapshot_date = "2026-03-31"
    enrich(graph, {"TinyLlama": lambda job: dict(CANNED_CLAIMS[job["kind"]])}, MemoryCache())
    graph.extraction_models = "canned"
    return graph


@pytest.fixture(scope="session")
def synthetic_graph() -> KnowledgeGraph:
    """Treat as read-only."""
    return build_synthetic()


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    for name in [n for n in os.environ if n.startswith("RCC_") and not n.startswith("RCC_TEST_")]:
        monkeypatch.delenv(name)
    return Settings(
        _env_file=None,
        object_store=(tmp_path / "store").as_uri(),
        neo4j_uri="bolt://unused:7687",
        neo4j_password="unused",
        customer_key=CUSTOMER_KEY,
        auth_disabled=True,
        revision_poll_s=3600,
    )


@pytest.fixture
def neo4j_settings() -> Neo4jSettings:
    uri = os.environ.get("RCC_TEST_NEO4J_URI")
    if not uri:
        pytest.skip("RCC_TEST_NEO4J_URI is not set")
    return Neo4jSettings(uri=uri, password=os.environ["RCC_TEST_NEO4J_PASSWORD"])


@pytest.fixture
def neo4j_db(neo4j_settings: Neo4jSettings) -> Iterator[GraphClient]:
    """An empty database. Only ever point this at a disposable server: it deletes everything."""
    client = GraphClient(neo4j_settings, interactive=False)
    client.run_in_batches("MATCH (n) CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 5000 ROWS")
    yield client
    client.close()


def required_file(variable: str) -> Path:
    value = os.environ.get(variable)
    if not value:
        pytest.skip(f"{variable} is not set")
    return Path(value)
