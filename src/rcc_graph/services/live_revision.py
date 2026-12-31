"""Keep the newest published revision in memory and swap it without downtime."""

from __future__ import annotations

import gc
import logging
import threading
import time

from rcc_graph.graphdb.client import GraphClient
from rcc_graph.graphdb.loader import node_count
from rcc_graph.resilience import Unavailable
from rcc_graph.retrieval.revision import Revision
from rcc_graph.storage.revisions import RevisionStore

log = logging.getLogger(__name__)


class LiveRevision:
    """Polls the pointer. A failed refresh keeps serving the revision that is already loaded."""

    def __init__(self, store: RevisionStore, db: GraphClient, poll_s: float) -> None:
        self._store = store
        self._db = db
        self._poll_s = poll_s
        self._revision: Revision | None = None
        self._etag: str | None = None
        self._expected_nodes = 0
        self._missing_in_neo4j = False
        self._last_success = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="live-revision", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    @property
    def loaded(self) -> bool:
        return self._revision is not None

    @property
    def seconds_since_refresh(self) -> float | None:
        return round(time.monotonic() - self._last_success, 1) if self._last_success else None

    def current(self) -> Revision:
        revision = self._revision
        if revision is None:
            raise Unavailable("graph revision", retry_after=15.0)
        return revision

    def require_in_neo4j(self, revision: Revision) -> None:
        """An empty database would answer "no paths", which reads like a fact. Fail instead."""
        if self._missing_in_neo4j and revision is self._revision:
            raise Unavailable("neo4j", retry_after=60.0)

    def refresh(self) -> None:
        pointer, etag = self._store.active_with_etag()
        if pointer is None:
            raise Unavailable("published revision", retry_after=30.0)
        if etag != self._etag:
            graph = self._store.load_revision(pointer.version)
            revision = Revision(pointer.version, pointer.reference_date, graph)
            self._revision, self._etag, self._expected_nodes = revision, etag, pointer.nodes
            self._missing_in_neo4j = False
            log.info("serving revision", extra={"build": pointer.version, "nodes": pointer.nodes})
            # Hundreds of thousands of long-lived objects: keep them out of every later GC pass.
            gc.unfreeze()
            gc.collect()
            gc.freeze()
        self._last_success = time.monotonic()
        self._check_neo4j(pointer.version)

    def _check_neo4j(self, version: str) -> None:
        try:
            found = node_count(self._db, version)
        except Unavailable:
            return  # the breaker already reports outages
        missing = found != self._expected_nodes
        if missing and not self._missing_in_neo4j:
            log.error("live revision is not in neo4j", extra={"build": version, "found": found})
        self._missing_in_neo4j = missing

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.refresh()
            except Unavailable as error:
                log.warning("waiting for a revision", extra={"dependency": error.dependency})
            except Exception:
                log.exception("revision refresh failed; the loaded revision stays live")
            self._stop.wait(self._poll_s if self._revision else min(self._poll_s, 5.0))
