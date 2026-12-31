"""Checks on the real BGE model. Slow and downloads weights, so they run only when asked for: pytest -m ml"""

from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.ml


@pytest.fixture(scope="module")
def encoder():
    if not os.environ.get("RCC_TEST_ML"):
        pytest.skip("RCC_TEST_ML is not set")
    from rcc_graph.embedding.bge import BgeEncoder

    return BgeEncoder()


def test_vectors_are_normalised_and_cover_the_end_of_long_text(encoder):
    padding = "webinar schedule and list notes " * 300  # several 384-token windows
    vectors = dict(encoder.encode([("plain", padding), ("tail", padding + "manufacturing plant sensor failure " * 40)]))
    for vector in vectors.values():
        assert len(vector) == 384
        assert sum(v * v for v in vector) == pytest.approx(1, abs=1e-4)
    query = encoder.embed_query("sensor failure in the factory")

    def similarity(name: str) -> float:
        return sum(a * b for a, b in zip(query, vectors[name], strict=True))

    assert similarity("tail") > similarity("plain") + 0.02
