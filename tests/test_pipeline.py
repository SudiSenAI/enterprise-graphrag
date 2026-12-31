"""Build and extract stages: checkpoints, resume, and refusing bad candidates. No database needed."""

from __future__ import annotations

import json

import pytest

from rcc_graph.config import Settings
from rcc_graph.ingest.assemble import IngestError
from rcc_graph.ingest.google import SourcesChanged
from rcc_graph.pipeline import stages
from rcc_graph.storage.revisions import Inputs
from rcc_graph.storage.snapshots import InvalidGraph, dump_snapshot, graph_version
from tests.support.fakes import Pipeline


@pytest.fixture
def pipeline(settings: Settings) -> Pipeline:
    return Pipeline(settings)


def test_build_then_extract_produces_the_reference_graph(pipeline, synthetic_graph):
    assert stages.build(pipeline.deps, "r1").state == "needs_extraction"
    status = stages.extract(pipeline.deps, "r1")
    assert (status.state, status.version) == ("ready", graph_version(synthetic_graph))
    assert pipeline.deps.revisions.load_revision(status.version).nodes == synthetic_graph.nodes
    assert pipeline.deps.revisions.active() is None, "nothing is live before publish"


def test_a_retried_stage_returns_its_checkpoint(pipeline):
    first = stages.build(pipeline.deps, "r1")
    fetched = pipeline.workbooks.fetches
    assert stages.build(pipeline.deps, "r1") == first
    assert pipeline.workbooks.fetches == fetched
    stages.extract(pipeline.deps, "r1")
    calls = pipeline.model_calls
    stages.extract(pipeline.deps, "r1")
    assert pipeline.model_calls == calls


def test_model_results_are_reused_by_later_runs(pipeline):
    for run in ("r1", "r2"):
        stages.build(pipeline.deps, run, force=True)
        stages.extract(pipeline.deps, run)
    assert pipeline.model_calls == 3


def test_an_edit_during_the_read_aborts_the_build(pipeline):
    def edit(number: int) -> None:
        pipeline.workbooks.revision["1"] += 1

    pipeline.workbooks.on_fetch = edit
    with pytest.raises(SourcesChanged):
        stages.build(pipeline.deps, "r1")
    assert pipeline.deps.objects.list("runs/") == []

    pipeline.workbooks.on_fetch = lambda number: None
    assert stages.build(pipeline.deps, "r1").state == "needs_extraction", "the retry succeeds"


def test_every_unreadable_workbook_is_reported(pipeline):
    def fail(number: int) -> None:
        if number in (2, 9):
            raise ConnectionError("gone")

    pipeline.workbooks.on_fetch = fail
    with pytest.raises(IngestError, match=r"B02 .*B09 "):
        stages.build(pipeline.deps, "r1")


def test_a_renamed_finance_tab_is_caught(pipeline):
    pipeline.workbooks.books[1] = [t._replace(title="Renamed") if t.title == "Breakdown Sales" else t
                                   for t in pipeline.workbooks.books[1]]  # fmt: skip
    with pytest.raises(IngestError, match="ledger"):
        stages.build(pipeline.deps, "r1")


def test_a_sudden_loss_of_records_is_refused(pipeline, synthetic_graph):
    pipeline.deps.revisions.save_revision("live", synthetic_graph)
    pipeline.deps.revisions.activate(synthetic_graph, "live", Inputs(), "Entities", None)
    pipeline.workbooks.books[4] = pipeline.workbooks.books[4][:1]
    pipeline.workbooks.books[3] = pipeline.workbooks.books[3][:1]
    stages.build(pipeline.deps, "r1")
    with pytest.raises(InvalidGraph, match="Refusing a drop"):
        stages.extract(pipeline.deps, "r1")


def test_changed_sessions_are_recorded_for_review(pipeline, synthetic_graph):
    pipeline.deps.revisions.save_revision("live", synthetic_graph)
    pipeline.deps.revisions.activate(synthetic_graph, "live", Inputs(), "Entities", None)
    march = next(t for t in pipeline.workbooks.books[5] if t.title == "March")
    march.rows[2][1].update({9: 80, 11: 80})
    stages.build(pipeline.deps, "r1")
    stages.extract(pipeline.deps, "r1")
    (change,) = json.loads(pipeline.deps.objects.get("runs/r1/changes.json").body)
    assert (change["before_cents"], change["after_cents"]) == (7525, 8000)


def test_extraction_can_be_switched_off(settings):
    pipeline = Pipeline(settings.model_copy(update={"extract_text": False}))
    status = stages.build(pipeline.deps, "r1")
    assert status.state == "ready"
    graph = pipeline.deps.revisions.load_revision(status.version)
    assert graph.extraction_models == "structured rules only"
    assert not any(edge["method"] == "llm" for edge in graph.edges.values())


def test_a_snapshot_zip_can_seed_the_system(pipeline, synthetic_graph):
    pipeline.deps.objects.put("inbox/snapshots/seed.zip", dump_snapshot(synthetic_graph))
    status = stages.build(pipeline.deps, "r1", snapshot_key="inbox/snapshots/seed.zip")
    assert (status.state, status.version) == ("ready", graph_version(synthetic_graph))
    assert pipeline.workbooks.fetches == 0


def test_a_missing_customer_key_stops_ingestion(settings):
    pipeline = Pipeline(settings.model_copy(update={"customer_key": type(settings.customer_key)("")}))
    with pytest.raises(ValueError, match="customer key"):
        stages.build(pipeline.deps, "r1")
