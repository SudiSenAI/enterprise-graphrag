from __future__ import annotations

import hashlib
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from rcc_graph.config import ApiKey, Settings
from rcc_graph.embedding.remote import RemoteEncoder
from rcc_graph.graphdb.client import GraphClient
from rcc_graph.pipeline import stages
from rcc_graph.resilience import CircuitBreaker, Unavailable
from rcc_graph.services import embedder
from rcc_graph.services.api import create_app
from rcc_graph.services.auth import new_api_key
from rcc_graph.storage.objects import open_store
from rcc_graph.storage.revisions import Inputs, RevisionStore
from tests.support.fakes import HashEncoder, Pipeline


class StubDatabase:
    """Answers the revision check; any other query behaves like a server that is down, or returns nothing."""

    def __init__(self, nodes: int, *, down: bool = False) -> None:
        self.nodes, self.down = nodes, down
        self.breaker = CircuitBreaker("neo4j")

    def read(self, statement: str, **_: Any) -> list[dict[str, Any]]:
        if self.down:
            raise Unavailable("neo4j", retry_after=10)
        return [{"n": self.nodes}] if "count(x)" in statement else []

    def close(self) -> None: ...


@pytest.fixture
def published(settings: Settings, synthetic_graph) -> RevisionStore:
    store = RevisionStore(open_store(settings.object_store))
    store.save_revision("v1", synthetic_graph)
    store.activate(synthetic_graph, "v1", Inputs(), "Entities", None)
    return store


def client(settings: Settings, database: Any) -> TestClient:
    return TestClient(create_app(settings, database, HashEncoder()), raise_server_exceptions=False)


def wait_ready(api: TestClient) -> None:
    import time

    for _ in range(100):
        if api.get("/readyz").status_code == 200:
            return
        time.sleep(0.05)
    raise AssertionError("API did not become ready")


@pytest.fixture
def api(settings, published, synthetic_graph) -> Iterator[TestClient]:
    with client(settings, StubDatabase(len(synthetic_graph.nodes))) as api:
        wait_ready(api)
        yield api


def ask(api: TestClient, question: str, **extra: Any) -> httpx.Response:
    return api.post("/v1/ask", json={"question": question, **extra})


def test_revenue_question(api):
    body = ask(api, "What is the total revenue for DIT?").json()
    assert (body["route"], body["revision"], body["data_cut"]) == ("calc", "v1", "2026-03-31")
    total = body["result"]["total"]
    assert total["combined_cents"] == total["reported_cents"] + total["provisional_cents"]
    assert "sessions" not in body["result"]
    assert body["result"]["session_count"] > 0
    full = ask(api, "What is the total revenue for DIT?", include_sessions=True).json()
    assert sum(s["amount_cents"] for s in full["result"]["sessions"]) == total["combined_cents"]


def test_paths_carry_readable_text_and_a_link_to_every_source_row(api):
    body = ask(api, "Kira Stone and DIT").json()
    path = body["result"]["paths"][0]
    assert path["text"].startswith("Kira Stone —")
    evidence = path["steps"][0]["evidence"]
    assert evidence["url"].startswith("https://docs.google.com/spreadsheets/d/")
    assert api.get(f"/v1/sources/{evidence['ref']}").json() == evidence
    assert api.get("/v1/sources/B99.T001.R1").status_code == 404


def test_reference_endpoints(api):
    assert len(api.get("/v1/schema").json()["labels"]) == 54
    assert len(api.get("/v1/sources").json()["tabs"]) == 54
    audit = api.get("/v1/audit")
    assert "Daily Income Trader webinar revenue" in audit.text
    assert "default-src 'none'" in audit.headers["content-security-policy"]


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/v1/ask", {"question": ""}),
        ("/v1/ask", {"question": "x" * 1001}),
        ("/v1/ask", {"question": "ok", "limit": 1000}),
        ("/v1/ask", {"question": "ok", "cypher": "MATCH (n) DETACH DELETE n"}),
        ("/v1/trace", {"pattern": "nope"}),
        ("/v1/calculate", {"start_month": 5, "end_month": 2}),
    ],
)
def test_invalid_requests_are_rejected(api, path: str, body: dict):
    assert api.post(path, json=body).status_code == 422


def test_neo4j_outage_only_affects_answers_that_need_it(settings, published):
    with client(settings, StubDatabase(0, down=True)) as api:
        wait_ready(api)
        assert ask(api, "What is the total revenue for DIT?").status_code == 200
        assert ask(api, "Kira Stone and DIT").status_code == 200

        failed = ask(api, "Who manages DIT email campaigns?")
        assert failed.status_code == 503
        assert failed.json()["dependency"] == "neo4j"
        assert int(failed.headers["retry-after"]) >= 1

        degraded = ask(api, "suppression sync tool").json()
        assert degraded["result"]["degraded"] == ["neo4j"]
        assert degraded["result"]["source_rows"], "keyword search still answers"


def test_an_empty_database_is_an_error_not_an_empty_answer(settings, published):
    with client(settings, StubDatabase(0)) as api:
        wait_ready(api)
        assert ask(api, "Who manages DIT email campaigns?").status_code == 503


def test_not_ready_before_anything_is_published(settings):
    with client(settings, StubDatabase(0)) as api:
        assert api.get("/healthz").status_code == 200
        assert api.get("/readyz").status_code == 503
        assert ask(api, "What is the total revenue for DIT?").status_code == 503


def test_a_new_revision_is_picked_up_without_a_restart(settings, published, synthetic_graph):
    settings = settings.model_copy(update={"revision_poll_s": 0.05})
    with client(settings, StubDatabase(len(synthetic_graph.nodes))) as api:
        wait_ready(api)
        published.save_revision("v2", synthetic_graph)
        _, etag = published.active_with_etag()
        published.activate(synthetic_graph, "v2", Inputs(), "Entities", etag)
        import time

        for _ in range(100):
            if ask(api, "What is the total revenue for DIT?").json()["revision"] == "v2":
                break
            time.sleep(0.05)
        else:
            raise AssertionError("revision was not refreshed")

        # A corrupt next revision must not take the service down.
        published.objects.put("revisions/v3/graph.zip", b"not a zip")
        _, etag = published.active_with_etag()
        published.activate(synthetic_graph, "v3", Inputs(), "Entities", etag)
        time.sleep(0.3)
        assert ask(api, "What is the total revenue for DIT?").json()["revision"] == "v2"


# --- access control ---


def test_keys_and_roles(settings, published, synthetic_graph):
    secrets = {role: new_api_key(role, role)[0] for role in ("reader", "admin")}
    keys = [ApiKey(id=r, sha256=hashlib.sha256(k.encode()).hexdigest(), role=r) for r, k in secrets.items()]
    locked = settings.model_copy(update={"auth_disabled": False, "api_keys": keys})
    with client(locked, StubDatabase(len(synthetic_graph.nodes))) as api:
        wait_ready(api)
        assert api.get("/v1/schema").status_code == 401
        assert api.get("/v1/schema", headers={"X-API-Key": "wrong"}).status_code == 401
        assert api.get("/v1/schema", headers={"X-API-Key": secrets["reader"]}).status_code == 200
        assert api.post("/v1/admin/refresh", headers={"X-API-Key": secrets["reader"]}).status_code == 403
        assert api.post("/v1/admin/refresh", headers={"X-API-Key": secrets["admin"]}).status_code == 501


def test_the_api_refuses_to_start_without_access_control(settings):
    with pytest.raises(ValueError, match="RCC_API_KEYS"):
        create_app(settings.model_copy(update={"auth_disabled": False}), StubDatabase(0), HashEncoder())


def test_questions_are_not_logged(api, caplog):
    with caplog.at_level("INFO"):
        response = ask(api, "What is Kira Stone responsible for revenue wise?")
    assert response.headers["x-request-id"]
    assert "Kira Stone" not in caplog.text


# --- embedder service and client ---


def test_embedder_round_trip(settings):
    with TestClient(embedder.create_app(HashEncoder())) as service:

        def forward(request: httpx.Request) -> httpx.Response:
            answer = service.post(request.url.path, content=request.content, headers=dict(request.headers))
            return httpx.Response(answer.status_code, json=answer.json())

        remote = RemoteEncoder("http://embedder", transport=httpx.MockTransport(forward))
        assert remote.embed_query("cart") == pytest.approx(HashEncoder().embed_query("cart"))


def test_embedder_outage_opens_the_circuit():
    calls = []

    def refuse(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ConnectError("refused")

    remote = RemoteEncoder("http://embedder", transport=httpx.MockTransport(refuse))
    for _ in range(5):
        with pytest.raises(Unavailable):
            remote.embed_query("x")
    assert remote.breaker.state == "open"
    before = len(calls)
    with pytest.raises(Unavailable):
        remote.embed_query("x")
    assert len(calls) == before


# --- everything together ---


@pytest.mark.neo4j
def test_published_graph_answers_questions_over_http(settings, neo4j_settings, neo4j_db):
    pipeline = Pipeline(settings, lambda: GraphClient(neo4j_settings, interactive=False))
    stages.build(pipeline.deps, "r1")
    stages.extract(pipeline.deps, "r1")
    stages.publish(pipeline.deps, "r1")
    with client(settings, GraphClient(neo4j_settings, interactive=True)) as api:
        wait_ready(api)
        manager = ask(api, "Who manages DIT email campaigns?").json()
        assert "Pia Holt —MANAGES→ DIT holiday promo NEW1 —PROMOTES→ DIT" in manager["answer"]
        search = ask(api, "suppression sync tool").json()["result"]
        assert search["degraded"] == []
        assert len(search["matches"]) == 8
        traced = api.post("/v1/trace", json={"pattern": "customers", "product": "DIT", "limit": 3}).json()
        assert all(p["nodes"][0]["kind"] == "Customer" for p in traced["paths"])
        hostile = api.post("/v1/trace", json={"pattern": "roles", "person": "x' OR 1=1 //"}).json()
        assert hostile["paths"] == []
