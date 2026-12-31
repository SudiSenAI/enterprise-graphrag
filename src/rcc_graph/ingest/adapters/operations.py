"""Rooms, pages, fulfilment, engineering assets, editorial work and Aurora planning data."""

from __future__ import annotations

from collections.abc import Callable

from rcc_graph.core.text import clean, day, hashid, norm, safe
from rcc_graph.ingest.adapters.entities import link_presenters, link_product, link_staff
from rcc_graph.ingest.context import IngestContext, Row
from rcc_graph.ingest.vocabulary import product_code, products_mentioned, usable


def operations_row(ctx: IngestContext, book: int, tab: str, row: Row, index: int) -> bool:
    if book == 3:
        handler = _PLANNING.get(tab)
        if not usable(row.get(1)) or not handler:
            return False
        handler(ctx, row)
        return True
    if book == 6 and tab == "live room info":
        return index > 2 and _room(ctx, row)
    if book == 6 and "feature requests" in tab:
        return _feature_request(ctx, row)
    if book == 2 and tab == "cta links":
        return _page(ctx, row)
    if book == 7 and tab == "cart qc":
        return _cart_check(ctx, row)
    if book == 5 and tab == "evergreen":
        return _evergreen(ctx, row)
    if book == 13:
        return _news_article(ctx, row, index)
    simple = _BY_BOOK.get(book)
    return simple(ctx, row) if simple else False


# --- Company operations -------------------------------------------------------------------------


def _room(ctx: IngestContext, row: Row) -> bool:
    if not product_code(row.get(1)):
        return False
    graph = ctx.graph
    product = link_product(graph, row.get(1))
    name = safe(row.get(2) or row.get(3) or row.get(1))
    room = graph.source("Room", name, key=name, usage=safe(row.get(3)), stream=safe(row.get(7)))
    graph.edge(product, "HAS_ROOM", room)
    for column, relation, kind in (
        (10, "USES_FUNNEL", "Funnel"),
        (11, "USES_PAGE", "Page"),
        (9, "USES_LIST", "Audience"),
    ):
        if usable(row.get(column)):
            graph.edge(room, relation, graph.node(kind, safe(row.get(column))))
    return True


def _feature_request(ctx: IngestContext, row: Row) -> bool:
    if not clean(row.get(1)):
        return False
    request = ctx.graph.source("FeatureRequest", safe(row.get(1), 215), response=safe(row.get(4)))
    ctx.graph.task("request", request, row.get(1))
    return True


def _page(ctx: IngestContext, row: Row) -> bool:
    if not usable(row.get(1)):
        return False
    graph = ctx.graph
    page = graph.source("Page", safe(row.get(1)), key=norm(row.get(1)), placement=safe(row.get(2)))
    if usable(row.get(3)):
        graph.edge(page, "LINKS_TO", graph.node("Offer", safe(row.get(3))))
    return True


def _fulfillment(ctx: IngestContext, row: Row) -> bool:
    if not usable(row.get(1)):
        return False
    graph = ctx.graph
    item = graph.source("Fulfillment", safe(row.get(1)), service=safe(row.get(3)), schedule=safe(row.get(5)))
    link_presenters(ctx, row.get(4), item, "MENTORS")
    for code in products_mentioned(ctx.codes, row.get(2)):
        graph.edge(item, "PROMOTES", link_product(graph, code), "rule")
    return True


def _database_asset(ctx: IngestContext, row: Row) -> bool:
    """Infrastructure names stay out of the graph: only a hash identifies the asset."""
    if not row.get(3):
        return False
    asset = ctx.graph.source(
        "DatabaseAsset",
        "Asset " + hashid(norm(row.get(3)))[:10],
        inUse=safe(row.get(4), 20),
        outdated=safe(row.get(5), 20),
    )
    link_staff(ctx.graph, row.get(6), "Developer", asset)
    return True


def _news_article(ctx: IngestContext, row: Row, index: int) -> bool:
    if not (row.get(2) or row.get(3)):
        return False
    graph = ctx.graph
    article = graph.source("Article", safe(row.get(3)) or f"Missing title {index}", action=safe(row.get(1)))
    if usable(row.get(4)):
        graph.edge(article, "COVERS", graph.node("Ticker", safe(row.get(4))))
    return True


def _sykes_article(ctx: IngestContext, row: Row) -> bool:
    if not (usable(row.get(1)) or usable(row.get(3))):
        return False
    graph = ctx.graph
    article = graph.source("Article", safe(row.get(3) or row.get(1), 220), action=safe(row.get(2)))
    if usable(row.get(1)):
        graph.edge(article, "COVERS", graph.node("Topic", safe(row.get(1))))
    return True


def _targeting(ctx: IngestContext, row: Row) -> bool:
    pitched, based_on = product_code(row.get(1)), product_code(row.get(2))
    if not (pitched and based_on):
        return False
    graph = ctx.graph
    plan = graph.source("Targeting", f"{pitched} · {based_on}")
    graph.edge(plan, "PITCHES", link_product(graph, pitched))
    graph.edge(plan, "BASED_ON", link_product(graph, based_on))
    return True


def _cart_check(ctx: IngestContext, row: Row) -> bool:
    if not product_code(row.get(5)):
        return False
    graph = ctx.graph
    offer = graph.source(
        "Offer",
        safe(row.get(7) or row.get(5)),
        day=day(row.get(4)),
        qc=safe(row.get(2)),
        issue=safe(row.get(13)),
    )
    graph.edge(link_product(graph, row.get(5)), "HAS_OFFER", offer)
    return True


def _evergreen(ctx: IngestContext, row: Row) -> bool:
    if not product_code(row.get(3)):
        return False
    graph = ctx.graph
    creative = graph.source("Creative", safe(row.get(10) or row.get(3)), format="evergreen", day=day(row.get(1)))
    graph.edge(creative, "PROMOTES", link_product(graph, row.get(3)))
    return True


_BY_BOOK: dict[int, Callable[[IngestContext, Row], bool]] = {
    11: _fulfillment,
    12: _database_asset,
    16: _targeting,
    17: _sykes_article,
}


# --- Aurora planning ----------------------------------------------------------------------------


def _aurora_product(ctx: IngestContext, row: Row) -> None:
    graph = ctx.graph
    product = graph.source(
        "Product", safe(row.get(1)), key=norm(row.get(1)), lifecycle=safe(row.get(8)), category=safe(row.get(3))
    )
    graph.edge(product, "BUILT_AT", graph.node("Plant", safe(row.get(5))))
    graph.edge(product, "IN_REGION", graph.node("Region", safe(row.get(6))))
    graph.edge(product, "BELONGS_TO", graph.node("BusinessUnit", safe(row.get(2))))


def _aurora_kpi(ctx: IngestContext, row: Row) -> None:
    graph = ctx.graph
    kpi = graph.source(
        "KPI",
        safe(row.get(5)),
        month=safe(row.get(1)),
        quarter=safe(row.get(2)),
        target=safe(row.get(6)),
        note=safe(row.get(7)),
    )
    graph.edge(kpi, "IN_REGION", graph.node("Region", safe(row.get(3))))
    graph.edge(kpi, "FOR_UNIT", graph.node("BusinessUnit", safe(row.get(4))))


def _aurora_plant(ctx: IngestContext, row: Row) -> None:
    graph = ctx.graph
    plant = graph.source(
        "Plant", safe(row.get(1)), key=norm(row.get(1)), risk=safe(row.get(4)), constraint=safe(row.get(8))
    )
    graph.edge(plant, "IN_REGION", graph.node("Region", safe(row.get(2))))


def _aurora_region(ctx: IngestContext, row: Row) -> None:
    ctx.graph.source("Region", safe(row.get(1)), key=norm(row.get(1)), outlook=safe(row.get(2)))


def _aurora_risk(ctx: IngestContext, row: Row) -> None:
    graph = ctx.graph
    risk = graph.source("Risk", safe(row.get(1)), severity=safe(row.get(2)), status=safe(row.get(5)))
    graph.edge(risk, "AFFECTS", graph.node("Department", safe(row.get(3))))
    graph.edge(risk, "OWNED_BY", graph.node("Position", safe(row.get(6))))


def _aurora_priority(ctx: IngestContext, row: Row) -> None:
    graph = ctx.graph
    priority = graph.source("Priority", safe(row.get(1)), status=safe(row.get(3)), note=safe(row.get(6)))
    graph.edge(priority, "OWNED_BY", graph.node("Position", safe(row.get(2))))
    graph.task("issue", priority, row.get(6))


def _aurora_scenario(ctx: IngestContext, row: Row) -> None:
    ctx.graph.source("Scenario", safe(row.get(1)), growthAssumption=safe(row.get(2)))


_PLANNING: dict[str, Callable[[IngestContext, Row], None]] = {
    "product line mapping": _aurora_product,
    "kpi targets": _aurora_kpi,
    "manufacturing plant status": _aurora_plant,
    "regional forecast assumptions": _aurora_region,
    "risk flags": _aurora_risk,
    "executive priority tracker": _aurora_priority,
    "scenario assumptions": _aurora_scenario,
}
