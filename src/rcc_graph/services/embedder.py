"""Embedder service: keeps the BGE model warm so the query API can stay small."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import BaseModel, Field

from rcc_graph.config import get_settings
from rcc_graph.embedding import QueryEncoder, Vector
from rcc_graph.observability import configure_logging
from rcc_graph.resilience import Bulkhead
from rcc_graph.services import middleware


class EmbedRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


def create_app(encoder: QueryEncoder | None = None) -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    loaded: list[QueryEncoder] = [encoder] if encoder else []
    # One forward pass at a time: torch already uses every core, so parallel passes only add latency.
    slot = Bulkhead("embedder", limit=1, max_wait=2.0)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if not loaded:
            from rcc_graph.embedding.bge import BgeEncoder

            loaded.append(BgeEncoder())
        loaded[0].embed_query("warm up")
        yield

    app = FastAPI(title="RCC embedder", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None)
    middleware.install(app, settings.max_concurrent_requests)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "alive"}  # startup blocks until the model is warm

    @app.post("/v1/embed-query")
    def embed_query(request: EmbedRequest) -> dict[str, Vector]:
        return {"vector": slot.call(lambda: loaded[0].embed_query(request.question))}

    return app
