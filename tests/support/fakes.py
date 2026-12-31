from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Iterator
from typing import Any

from rcc_graph.config import Settings
from rcc_graph.graphdb.client import GraphClient
from rcc_graph.ingest.context import SheetTab
from rcc_graph.pipeline.stages import Dependencies
from rcc_graph.storage.objects import open_store
from tests.support.workbooks import CANNED_CLAIMS, synthetic_workbooks


class FakeWorkbooks:
    """In-memory Google source whose workbooks can be edited between or during runs."""

    def __init__(self) -> None:
        self.books = synthetic_workbooks()
        self.revision = {str(number): 1 for number in self.books}
        self.fetches = 0
        self.on_fetch: Callable[[int], None] = lambda number: None

    def versions(self) -> dict[str, tuple[str | None, str | None]]:
        return {number: (str(version), None) for number, version in self.revision.items()}

    def fetch(self, number: int) -> list[SheetTab]:
        self.fetches += 1
        self.on_fetch(number)
        return self.books[number]


class HashEncoder:
    """Deterministic unit vectors: equal text gives equal vectors."""

    def __init__(self) -> None:
        self.encoded = 0

    def embed_query(self, question: str) -> list[float]:
        return self._vector(question)

    def encode(self, pairs: Iterable[tuple[str, str]]) -> Iterator[tuple[str, list[float]]]:
        for uid, text in pairs:
            self.encoded += 1
            yield uid, self._vector(text)

    @staticmethod
    def _vector(text: str) -> list[float]:
        raw = hashlib.shake_256(text.encode()).digest(384)
        values = [byte - 127.5 for byte in raw]
        size = sum(v * v for v in values) ** 0.5
        return [v / size for v in values]


class Pipeline:
    """Dependencies with every external system replaced, plus counters for assertions."""

    def __init__(self, settings: Settings, database: Callable[[], GraphClient] | None = None) -> None:
        self.workbooks = FakeWorkbooks()
        self.encoder = HashEncoder()
        self.model_calls = 0

        def no_database() -> GraphClient:
            raise AssertionError("this stage must not open Neo4j")

        self.deps = Dependencies(
            settings=settings,
            objects=open_store(settings.object_store),
            source=lambda: self.workbooks,
            database=database or no_database,
            encoder=lambda: self.encoder,
            extractor=lambda model: self._extract,
        )

    def _extract(self, job: dict[str, Any]) -> dict[str, Any]:
        self.model_calls += 1
        return dict(CANNED_CLAIMS[job["kind"]])
