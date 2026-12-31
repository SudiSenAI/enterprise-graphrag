"""Vector embeddings: what gets embedded, the local encoder, and the client for the embedder service."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Protocol

from rcc_graph.core.text import clean

Vector = list[float]


class PassageEncoder(Protocol):
    def encode(self, pairs: Iterable[tuple[str, str]]) -> Iterator[tuple[str, Vector]]: ...


class QueryEncoder(Protocol):
    def embed_query(self, question: str) -> Vector: ...


def query_text(question: str) -> str:
    """BGE expects this instruction in front of a query, never in front of a passage."""
    return "Represent this sentence for searching relevant passages: " + clean(question)[:820]
