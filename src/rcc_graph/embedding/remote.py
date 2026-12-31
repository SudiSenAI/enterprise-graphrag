"""Client for the embedder service, used by the query API so that it does not need torch."""

from __future__ import annotations

import httpx

from rcc_graph.embedding import Vector
from rcc_graph.models import EMBEDDING_DIMENSIONS
from rcc_graph.resilience import CircuitBreaker, RetryPolicy, Unavailable


def _is_transient(error: BaseException) -> bool:
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code in (429, 502, 503, 504)
    return isinstance(error, httpx.TransportError)


class RemoteEncoder:
    def __init__(self, base_url: str, timeout: float = 3.0, transport: httpx.BaseTransport | None = None) -> None:
        self._client = httpx.Client(base_url=base_url, timeout=httpx.Timeout(timeout, connect=1.0), transport=transport)
        self._policy = RetryPolicy("embedder", _is_transient, attempts=3, base=0.1, cap=1.0, deadline=6.0)
        self.breaker = CircuitBreaker("embedder", failures=5, reset_after=15.0, trips_on=_is_transient)

    def embed_query(self, question: str) -> Vector:
        def request() -> Vector:
            response = self._client.post("/v1/embed-query", json={"question": question})
            response.raise_for_status()
            vector: Vector = response.json()["vector"]
            if len(vector) != EMBEDDING_DIMENSIONS:
                raise ValueError("Embedder returned the wrong number of dimensions")
            return vector

        try:
            return self.breaker.call(lambda: self._policy.call(request))
        except httpx.HTTPError as error:
            raise Unavailable("embedder") from error

    def close(self) -> None:
        self._client.close()
