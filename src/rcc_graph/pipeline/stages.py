"""The pipeline: build -> extract (when there is text) -> publish.

Each stage is one container run. It reads the previous stage's checkpoint, writes its
own, and returns early when its checkpoint already exists, so any stage can be retried.
The live revision changes only in the last step of publish.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from functools import partial
from typing import Literal, Protocol
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from rcc_graph.config import Settings
from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.embedding import PassageEncoder
from rcc_graph.extraction.claims import Claim, Extractor, Job, enrich
from rcc_graph.finance.resolve import resolve_finance
from rcc_graph.graphdb.client import GraphClient
from rcc_graph.graphdb.loader import node_count, prune_revisions, set_active, stage_graph, verify_monthly_totals
from rcc_graph.graphdb.vectors import index_embeddings
from rcc_graph.ingest.assemble import assemble
from rcc_graph.ingest.catalog import load_catalog
from rcc_graph.ingest.context import Pseudonymizer, SheetTab
from rcc_graph.ingest.google import SourcesChanged, SourceVersion, prefetched
from rcc_graph.ingest.pdfs import add_pdfs
from rcc_graph.pipeline.changes import guard_against_shrink, session_changes
from rcc_graph.storage.objects import ObjectStore
from rcc_graph.storage.revisions import ActivePointer, Inputs, RevisionStore
from rcc_graph.storage.snapshots import InvalidGraph, dump_snapshot, graph_version, load_snapshot, validate_graph

log = logging.getLogger(__name__)
PDF_PREFIX = "inbox/pdfs/"


class WorkbookSource(Protocol):
    def versions(self) -> dict[str, SourceVersion]: ...
    def fetch(self, number: int) -> list[SheetTab]: ...


class RunStatus(BaseModel):
    """Read by Step Functions to choose the next state."""

    run_id: str
    state: Literal["unchanged", "needs_extraction", "ready", "published"]
    version: str = ""
    inputs: Inputs = Field(default_factory=Inputs)


@dataclass
class Dependencies:
    """Factories, so that a stage only opens the connections and models it needs."""

    settings: Settings
    objects: ObjectStore
    source: Callable[[], WorkbookSource]
    database: Callable[[], GraphClient]
    encoder: Callable[[], PassageEncoder]
    extractor: Callable[[str], Extractor]

    @property
    def revisions(self) -> RevisionStore:
        return RevisionStore(self.objects)

    def today(self) -> date:
        """Sessions are dated in Eastern time, so the data cut is too."""
        return datetime.now(ZoneInfo(self.settings.business_timezone)).date()


# --- build --------------------------------------------------------------------------------------


def build(deps: Dependencies, run_id: str, *, force: bool = False, snapshot_key: str = "") -> RunStatus:
    """Produce a candidate graph from the live workbooks, or from a snapshot ZIP already in storage."""
    if (done := _status(deps, run_id)) is not None:
        log.info("build already complete", extra={"state": done.state})
        return done
    if snapshot_key:
        graph, inputs = _from_snapshot(deps, snapshot_key)
    else:
        source = deps.source()
        inputs = Inputs(drive=source.versions(), pdfs=_pdf_digests(deps.objects))
        active = deps.revisions.active()
        if active and not force and active.inputs == inputs:
            return _save_status(deps, _when_unchanged(deps, run_id, active))
        graph = _from_workbooks(deps, source, inputs)
    if graph.jobs and deps.settings.extract_text:
        deps.objects.put(_run_key(run_id, "candidate.zip"), dump_snapshot(graph))
        deps.objects.put(_run_key(run_id, "jobs.json"), json.dumps(graph.jobs, ensure_ascii=False).encode())
        return _save_status(deps, RunStatus(run_id=run_id, state="needs_extraction", inputs=inputs))
    graph.extraction_models = graph.extraction_models or "structured rules only"
    return _finalize(deps, run_id, graph, inputs)


def _from_workbooks(deps: Dependencies, source: WorkbookSource, inputs: Inputs) -> KnowledgeGraph:
    catalog = load_catalog()
    pseudonyms = Pseudonymizer(deps.settings.customer_key.get_secret_value())
    with prefetched(source.fetch, catalog.ingest_order, deps.settings.fetch_workers) as fetch:
        ctx = assemble(catalog, fetch, pseudonyms)
    if source.versions() != inputs.drive:
        raise SourcesChanged("A workbook changed while it was being read. Nothing was published.")
    resolve_finance(ctx)
    graph = ctx.graph
    graph.snapshot_date = deps.today().isoformat()
    _add_pdfs(deps, graph)
    return graph


def _from_snapshot(deps: Dependencies, key: str) -> tuple[KnowledgeGraph, Inputs]:
    stored = deps.objects.get(key)
    if stored is None:
        raise FileNotFoundError(f"No snapshot at {key}")
    graph = load_snapshot(stored.body)
    _add_pdfs(deps, graph)
    # No Drive fingerprint: the next scheduled run always compares against the live workbooks.
    return graph, Inputs()


def _when_unchanged(deps: Dependencies, run_id: str, active: ActivePointer) -> RunStatus:
    """Skip the run, unless Neo4j lost the live revision (for example after a volume loss)."""
    database = deps.database()
    try:
        intact = node_count(database, active.version) == active.nodes
    finally:
        database.close()
    if not intact:
        log.error("live revision is missing from neo4j; restoring it", extra={"build": active.version})
    return RunStatus(
        run_id=run_id, state="unchanged" if intact else "ready", version=active.version, inputs=active.inputs
    )


def _pdf_digests(objects: ObjectStore) -> dict[str, str]:
    digests = {}
    for key in objects.list(PDF_PREFIX):
        stored = objects.get(key)
        if key.lower().endswith(".pdf") and stored:
            digests[key.removeprefix(PDF_PREFIX)] = hashlib.sha256(stored.body).hexdigest()
    return digests


def _add_pdfs(deps: Dependencies, graph: KnowledgeGraph) -> None:
    uploads = {}
    for name in _pdf_digests(deps.objects):
        stored = deps.objects.get(PDF_PREFIX + name)
        if stored:
            uploads[name] = stored.body
    if uploads:
        add_pdfs(graph, uploads)


# --- extract ------------------------------------------------------------------------------------


class _StoredClaims:
    """Claim cache in object storage. Keys already include the model, the job kind and the text."""

    def __init__(self, objects: ObjectStore) -> None:
        self._objects = objects

    def get(self, key: str) -> Claim | None:
        stored = self._objects.get(f"cache/claims/{key}.json")
        claim: Claim | None = json.loads(stored.body) if stored else None
        return claim

    def put(self, key: str, claim: Claim) -> None:
        self._objects.put(f"cache/claims/{key}.json", json.dumps(claim, ensure_ascii=False).encode())


def extract(deps: Dependencies, run_id: str) -> RunStatus:
    """Turn queued text into grounded claims. Resumes at the first passage without a cached result."""
    status = _require_status(deps, run_id)
    if status.state != "needs_extraction":
        return status
    candidate = deps.objects.get(_run_key(run_id, "candidate.zip"))
    jobs = deps.objects.get(_run_key(run_id, "jobs.json"))
    if candidate is None or jobs is None:
        raise FileNotFoundError(f"Run {run_id} has no candidate graph")
    graph = load_snapshot(candidate.body)
    graph.jobs = json.loads(jobs.body)

    models: list[str] = list(deps.settings.chat_models)
    extractors = {name: _LazyExtractor(partial(deps.extractor, name)) for name in models}
    enrich(graph, extractors, _StoredClaims(deps.objects), deps.settings.model_call_limit)
    graph.extraction_models = " ".join([graph.extraction_models, *models]).strip()
    return _finalize(deps, run_id, graph, status.inputs)


class _LazyExtractor:
    """Loads the weights on the first passage that is not cached, which may be never."""

    def __init__(self, factory: Callable[[], Extractor]) -> None:
        self._factory = factory
        self._loaded: Extractor | None = None

    def __call__(self, job: Job) -> Claim:
        if self._loaded is None:
            self._loaded = self._factory()
        return self._loaded(job)


def _finalize(deps: Dependencies, run_id: str, graph: KnowledgeGraph, inputs: Inputs) -> RunStatus:
    """Validate, compare with the live revision, and store the graph under its content hash."""
    validate_graph(graph)
    revisions = deps.revisions
    active = revisions.active()
    if active:
        guard_against_shrink(active, graph, deps.settings.max_shrink_percent)
        changes = session_changes(revisions.load_revision(active.version), graph)
        deps.objects.put(_run_key(run_id, "changes.json"), json.dumps(changes, indent=2).encode())
        log.info("sessions compared with the live revision", extra={"changed": len(changes)})
    version = graph_version(graph)
    revisions.save_revision(version, graph)
    log.info(
        "candidate ready",
        extra={"build": version, "nodes": len(graph.nodes), "edges": len(graph.edges), "checks": dict(graph.logs)},
    )
    return _save_status(deps, RunStatus(run_id=run_id, state="ready", version=version, inputs=inputs))


# --- publish ------------------------------------------------------------------------------------


def publish(deps: Dependencies, run_id: str) -> RunStatus:
    status = _require_status(deps, run_id)
    if status.state in ("unchanged", "published"):
        return status
    if status.state != "ready":
        raise InvalidGraph(f"Run {run_id} is not ready to publish ({status.state})")
    _activate(deps, run_id, status.version, status.inputs)
    return _save_status(deps, status.model_copy(update={"state": "published"}))


def rollback(deps: Dependencies, run_id: str, version: str) -> None:
    """Make an earlier revision live again.

    The current input fingerprint is kept, so scheduled runs stay idle until a source changes.
    """
    active = deps.revisions.active()
    _activate(deps, run_id, version, active.inputs if active else Inputs())


def _activate(deps: Dependencies, owner: str, version: str, inputs: Inputs) -> None:
    revisions, settings = deps.revisions, deps.settings
    with revisions.publish_lease(owner):
        _, etag = revisions.active_with_etag()
        graph = revisions.load_revision(version)
        database = deps.database()
        try:
            stage_graph(database, graph, version)
            index_embeddings(database, graph, version, settings.embed_scope, _LazyEncoder(deps.encoder))
            verify_monthly_totals(database, graph, version)
            set_active(database, version)
            pointer = revisions.activate(graph, version, inputs, settings.embed_scope, etag)
            log.info("revision live", extra={"build": version, "reference_date": str(pointer.reference_date)})
            # Older revisions go last, so a failure above never leaves readers without a graph.
            recent = list(dict.fromkeys(entry.version for entry in pointer.history))
            prune_revisions(database, keep=set(recent[: settings.keep_revisions_neo4j]))
        finally:
            database.close()
        revisions.prune_snapshots(settings.keep_revisions_storage)


class _LazyEncoder:
    def __init__(self, factory: Callable[[], PassageEncoder]) -> None:
        self._factory = factory

    def encode(self, pairs):  # type: ignore[no-untyped-def]
        return self._factory().encode(pairs)


# --- checkpoints --------------------------------------------------------------------------------


def _run_key(run_id: str, name: str) -> str:
    return f"runs/{run_id}/{name}"


def _status(deps: Dependencies, run_id: str) -> RunStatus | None:
    stored = deps.objects.get(_run_key(run_id, "status.json"))
    return RunStatus.model_validate_json(stored.body) if stored else None


def _require_status(deps: Dependencies, run_id: str) -> RunStatus:
    status = _status(deps, run_id)
    if status is None:
        raise FileNotFoundError(f"Run {run_id} has no build checkpoint")
    return status


def _save_status(deps: Dependencies, status: RunStatus) -> RunStatus:
    deps.objects.put(_run_key(status.run_id, "status.json"), status.model_dump_json(indent=2).encode())
    log.info("stage complete", extra={"state": status.state, "build": status.version})
    return status
