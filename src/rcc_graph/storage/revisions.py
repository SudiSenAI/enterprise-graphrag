"""Which graph revision is live, who may publish, and where each artifact is stored.

active.json                    the live revision; the query API follows this pointer
revisions/<version>/graph.zip  immutable content of each revision
runs/<run id>/...              checkpoints of one pipeline run
cache/claims/<key>.json        model output, reused across runs
locks/publish.json             publisher lease
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, Field

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.embedding.descriptions import EmbedScope
from rcc_graph.storage.objects import ObjectStore, PreconditionFailed
from rcc_graph.storage.snapshots import dump_snapshot, load_snapshot

log = logging.getLogger(__name__)

_ACTIVE = "active.json"
_LOCK = "locks/publish.json"
_HISTORY = 20


class Inputs(BaseModel):
    """Fingerprint of everything a build read, used to skip a run when nothing changed."""

    drive: dict[str, tuple[str | None, str | None]] = Field(default_factory=dict)
    pdfs: dict[str, str] = Field(default_factory=dict)


class Publication(BaseModel):
    version: str
    published_at: datetime


class ActivePointer(BaseModel):
    version: str
    reference_date: date
    nodes: int
    edges: int
    tabs: int
    inputs: Inputs = Field(default_factory=Inputs)
    embed_scope: EmbedScope = "Entities"
    published_at: datetime
    history: list[Publication] = Field(default_factory=list)  # newest first, including this one


class LeaseHeld(RuntimeError):
    """Another publisher is running."""


class RevisionStore:
    def __init__(self, objects: ObjectStore) -> None:
        self.objects = objects

    # --- artifacts ---

    def save_revision(self, version: str, graph: KnowledgeGraph) -> None:
        self.objects.put(self._revision_key(version), dump_snapshot(graph))

    def load_revision(self, version: str) -> KnowledgeGraph:
        stored = self.objects.get(self._revision_key(version))
        if stored is None:
            raise FileNotFoundError(f"Revision {version} is not in object storage")
        return load_snapshot(stored.body)

    def prune_snapshots(self, keep: int) -> None:
        """Delete snapshots that fell out of the publication history. The newest ``keep`` always stay."""
        pointer = self.active()
        if pointer is None:
            return
        published = list(dict.fromkeys(entry.version for entry in pointer.history))
        for version in published[keep:]:
            self.objects.delete(self._revision_key(version))
            log.info("snapshot pruned", extra={"build": version})

    @staticmethod
    def _revision_key(version: str) -> str:
        return f"revisions/{version}/graph.zip"

    # --- live pointer ---

    def active(self) -> ActivePointer | None:
        return self.active_with_etag()[0]

    def active_with_etag(self) -> tuple[ActivePointer | None, str | None]:
        stored = self.objects.get(_ACTIVE)
        if stored is None:
            return None, None
        return ActivePointer.model_validate_json(stored.body), stored.etag

    def activate(
        self, graph: KnowledgeGraph, version: str, inputs: Inputs, scope: EmbedScope, expected_etag: str | None
    ) -> ActivePointer:
        """Swing the pointer, but only if nobody moved it since ``expected_etag`` was read."""
        current, _ = self.active_with_etag()
        now = datetime.now(UTC)
        previous = current.history if current else []
        pointer = ActivePointer(
            version=version,
            reference_date=date.fromisoformat(graph.snapshot_date),
            nodes=len(graph.nodes),
            edges=len(graph.edges),
            tabs=len(graph.tabs),
            inputs=inputs,
            embed_scope=scope,
            published_at=now,
            history=[Publication(version=version, published_at=now), *previous][:_HISTORY],
        )
        body = pointer.model_dump_json(indent=2).encode()
        if expected_etag is None:
            self.objects.put(_ACTIVE, body, if_absent=True)
        else:
            self.objects.put(_ACTIVE, body, if_match=expected_etag)
        return pointer

    # --- publisher lease ---

    @contextmanager
    def publish_lease(self, owner: str, ttl: float = 120.0, clock: Callable[[], float] = time.time) -> Iterator[None]:
        """Hold the publisher lease and renew it in the background.

        If the holder dies, the lease expires after ``ttl`` seconds. The same ``owner``
        (a retry of the same run) can take it back immediately.
        """
        etag = self._acquire(owner, ttl, clock)
        stop = threading.Event()

        def renew() -> None:
            nonlocal etag
            while not stop.wait(ttl / 4):
                try:
                    etag = self._write_lease(owner, clock() + ttl, if_match=etag)
                except PreconditionFailed:
                    log.error("publisher lease lost", extra={"owner": owner})
                    return
                except Exception:
                    log.exception("lease renewal failed; retrying")

        thread = threading.Thread(target=renew, name="publish-lease", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=30)
            try:
                self._write_lease(owner, 0, if_match=etag)
            except PreconditionFailed:
                log.warning("lease already taken over", extra={"owner": owner})

    def _acquire(self, owner: str, ttl: float, clock: Callable[[], float]) -> str:
        try:
            return self._write_lease(owner, clock() + ttl, if_absent=True)
        except PreconditionFailed:
            pass
        stored = self.objects.get(_LOCK)
        if stored is None:
            raise LeaseHeld("Publisher lease changed hands; try again")
        lease = _Lease.model_validate_json(stored.body)
        if lease.owner != owner and lease.expires_at > clock():
            raise LeaseHeld(f"Run {lease.owner} is publishing")
        try:
            return self._write_lease(owner, clock() + ttl, if_match=stored.etag)
        except PreconditionFailed:
            raise LeaseHeld("Another run took the publisher lease") from None

    def _write_lease(self, owner: str, expires_at: float, **condition: Any) -> str:
        body = _Lease(owner=owner, expires_at=expires_at).model_dump_json().encode()
        return self.objects.put(_LOCK, body, **condition)


class _Lease(BaseModel):
    owner: str
    expires_at: float
