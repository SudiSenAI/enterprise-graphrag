"""Build the real dependencies from settings."""

from __future__ import annotations

from rcc_graph.config import Settings
from rcc_graph.embedding import PassageEncoder
from rcc_graph.extraction.claims import Extractor
from rcc_graph.graphdb.client import GraphClient
from rcc_graph.ingest.catalog import load_catalog
from rcc_graph.pipeline.stages import Dependencies, WorkbookSource
from rcc_graph.storage.objects import open_store


def dependencies(settings: Settings) -> Dependencies:
    def source() -> WorkbookSource:
        from rcc_graph.ingest.google import GoogleSource

        credentials = settings.google_service_account_json.get_secret_value()
        if not credentials or not settings.customer_key.get_secret_value():
            raise ValueError("Live ingestion needs RCC_GOOGLE_SERVICE_ACCOUNT_JSON and RCC_CUSTOMER_KEY")
        return GoogleSource.from_service_account(load_catalog(), credentials)

    def encoder() -> PassageEncoder:
        from rcc_graph.embedding.bge import BgeEncoder  # only the ML image has torch

        return BgeEncoder()

    def extractor(model: str) -> Extractor:
        from rcc_graph.extraction.local_model import LocalExtractor

        return LocalExtractor(model)

    return Dependencies(
        settings=settings,
        objects=open_store(settings.object_store),
        source=source,
        database=lambda: GraphClient(settings.neo4j, interactive=False),
        encoder=encoder,
        extractor=extractor,
    )
