"""Publishing against a real Neo4j: atomic switch, crash recovery, retention, repair, rollback."""

from __future__ import annotations

import pytest

from rcc_graph.core.ontology import NAMESPACE
from rcc_graph.graphdb import loader
from rcc_graph.graphdb.client import GraphClient
from rcc_graph.graphdb.vectors import similar
from rcc_graph.pipeline import stages
from rcc_graph.storage.objects import PreconditionFailed
from rcc_graph.storage.revisions import Inputs, LeaseHeld
from tests.support.fakes import Pipeline

pytestmark = pytest.mark.neo4j


@pytest.fixture
def pipeline(settings, neo4j_settings, neo4j_db) -> Pipeline:
    return Pipeline(settings, lambda: GraphClient(neo4j_settings, interactive=False))


def run(pipeline: Pipeline, run_id: str, **options) -> str:
    stages.build(pipeline.deps, run_id, **options)
    stages.extract(pipeline.deps, run_id)
    return stages.publish(pipeline.deps, run_id).version


def edit_march(pipeline: Pipeline, amount: float) -> None:
    march = next(t for t in pipeline.workbooks.books[5] if t.title == "March")
    march.rows[2][1].update({9: amount, 11: amount})
    pipeline.workbooks.revision["5"] += 1


def neo4j_active(db: GraphClient) -> str:
    return db.read("MATCH (s:RCCGraph {name: $name}) RETURN s.active AS active", name=NAMESPACE)[0]["active"]


def test_full_run_makes_the_graph_live(pipeline, neo4j_db, synthetic_graph):
    version = run(pipeline, "r1")
    assert loader.revision_counts(neo4j_db, version) == (len(synthetic_graph.nodes), len(synthetic_graph.edges))
    assert pipeline.deps.revisions.active().version == neo4j_active(neo4j_db) == version
    stored = neo4j_db.read(
        "MATCH (a:RCCEntity {build: $b})-[e]->(c:RCCEntity) RETURN DISTINCT a.kind AS a, type(e) AS r, c.kind AS c",
        b=version,
    )
    expected = {
        (synthetic_graph.nodes[a]["kind"], relation, synthetic_graph.nodes[c]["kind"])
        for a, relation, c in synthetic_graph.edges
    }
    assert {(row["a"], row["r"], row["c"]) for row in stored} == expected


def test_nothing_changed_means_no_rebuild(pipeline):
    run(pipeline, "r1")
    fetched = pipeline.workbooks.fetches
    assert stages.build(pipeline.deps, "r2").state == "unchanged"
    assert stages.publish(pipeline.deps, "r2").state == "unchanged"
    assert pipeline.workbooks.fetches == fetched


@pytest.mark.parametrize("step", ["stage_graph", "index_embeddings", "verify_monthly_totals", "set_active"])
def test_a_crash_at_any_step_leaves_the_live_revision_alone(pipeline, neo4j_db, monkeypatch, step):
    live = run(pipeline, "r1")
    edit_march(pipeline, 90)
    stages.build(pipeline.deps, "r2")
    stages.extract(pipeline.deps, "r2")

    with monkeypatch.context() as patch:

        def crash(*_, **__):
            raise RuntimeError(f"killed in {step}")

        patch.setattr(stages, step, crash)
        with pytest.raises(RuntimeError, match="killed"):
            stages.publish(pipeline.deps, "r2")
    assert pipeline.deps.revisions.active().version == live
    assert loader.node_count(neo4j_db, live) > 0

    published = stages.publish(pipeline.deps, "r2").version
    assert published != live
    assert pipeline.deps.revisions.active().version == published


def test_a_half_written_revision_is_completed_not_duplicated(pipeline, neo4j_db, synthetic_graph, monkeypatch):
    stages.build(pipeline.deps, "r1")
    stages.extract(pipeline.deps, "r1")
    real_write, writes = GraphClient.write, []

    def dies_after_30_writes(self, statement, **parameters):
        writes.append(statement)
        if len(writes) > 30:
            raise RuntimeError("container stopped")
        return real_write(self, statement, **parameters)

    with monkeypatch.context() as patch:
        patch.setattr(GraphClient, "write", dies_after_30_writes)
        with pytest.raises(RuntimeError, match="container stopped"):
            stages.publish(pipeline.deps, "r1")
    version = stages.publish(pipeline.deps, "r1").version
    assert loader.revision_counts(neo4j_db, version) == (len(synthetic_graph.nodes), len(synthetic_graph.edges))


def test_two_publishers_cannot_run_together(pipeline):
    stages.build(pipeline.deps, "r1")
    stages.extract(pipeline.deps, "r1")
    with pipeline.deps.revisions.publish_lease("other-run"), pytest.raises(LeaseHeld):
        stages.publish(pipeline.deps, "r1")
    assert pipeline.deps.revisions.active() is None


def test_a_pointer_moved_by_someone_else_is_not_overwritten(pipeline, synthetic_graph, monkeypatch):
    stages.build(pipeline.deps, "r1")
    stages.extract(pipeline.deps, "r1")

    def meanwhile(*_):
        pipeline.deps.revisions.activate(synthetic_graph, "other", Inputs(), "Entities", None)

    monkeypatch.setattr(stages, "set_active", meanwhile)
    with pytest.raises(PreconditionFailed):
        stages.publish(pipeline.deps, "r1")
    assert pipeline.deps.revisions.active().version == "other"


def test_old_revisions_are_pruned_and_can_still_be_restored(pipeline, neo4j_db):
    pipeline.deps.settings.keep_revisions_neo4j = 2
    versions = [run(pipeline, "r1")]
    for number, amount in enumerate((91, 92), start=2):
        edit_march(pipeline, amount)
        versions.append(run(pipeline, f"r{number}"))
    assert [loader.node_count(neo4j_db, v) > 0 for v in versions] == [False, True, True]

    stages.rollback(pipeline.deps, "undo", versions[0])
    assert pipeline.deps.revisions.active().version == neo4j_active(neo4j_db) == versions[0]
    assert loader.node_count(neo4j_db, versions[0]) > 0
    assert stages.build(pipeline.deps, "r9").state == "unchanged", "a schedule must not undo the rollback"


def test_a_wiped_database_is_restored_by_the_next_scheduled_run(pipeline, neo4j_db):
    version = run(pipeline, "r1")
    neo4j_db.write("MATCH (n) DETACH DELETE n")
    status = stages.build(pipeline.deps, "r2")
    assert (status.state, status.version) == ("ready", version)
    stages.publish(pipeline.deps, "r2")
    assert loader.node_count(neo4j_db, version) > 0


def test_embeddings_are_reused_when_a_revision_is_published_again(pipeline):
    version = run(pipeline, "r1")
    encoded = pipeline.encoder.encoded
    assert encoded > 0
    stages.rollback(pipeline.deps, "again", version)
    assert pipeline.encoder.encoded == encoded


def test_vector_search_is_not_starved_by_other_revisions(pipeline, neo4j_db):
    """Identical vectors in a second revision compete for the candidate pool."""
    first = run(pipeline, "r1")
    edit_march(pipeline, 93)
    second = run(pipeline, "r2")
    vector = pipeline.encoder.embed_query("anything")
    for build in (first, second):
        rows = similar(neo4j_db, build, vector, "Company", 60)
        assert len(rows) == 60
        assert len({row["id"] for row in rows}) == 60


def test_labels_outside_the_ontology_never_reach_cypher(neo4j_db, synthetic_graph):
    import copy

    graph = copy.deepcopy(synthetic_graph)
    next(iter(graph.nodes.values()))["kind"] = "X`) DETACH DELETE x //"
    with pytest.raises(ValueError, match="outside the ontology"):
        loader.stage_graph(neo4j_db, graph, "bad")
