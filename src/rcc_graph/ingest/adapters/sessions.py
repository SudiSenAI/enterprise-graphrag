"""Webinar sessions from the reporting, tracking, schedule and KPI workbooks."""

from __future__ import annotations

from typing import Any

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.core.text import cents, clean, day, hashid, minute, norm, safe
from rcc_graph.ingest.adapters.entities import link_audience, link_presenters, link_product, link_staff
from rcc_graph.ingest.context import IngestContext, MirrorRow, Row, SessionCheck
from rcc_graph.ingest.vocabulary import pick, product_code, usable

REPORTING, TRACKING, SCHEDULE = 1, 5, 7


def webinar_id(product: str, on: str, at: str) -> str:
    return hashid("Company", "Webinar", norm(f"{product}|{on}|{at}"))


def add_session(graph: KnowledgeGraph, product: Any, on: str, at: str) -> str:
    """One Webinar per product, date and local time, whichever workbook mentions it first."""
    code = product_code(product)
    if not (code and on and at):
        return ""
    webinar = graph.source("Webinar", f"{code} · {on} {at}", key=f"{code}|{on}|{at}", product=code, day=on, time=at)
    graph.edge(webinar, "PROMOTES", link_product(graph, code))
    return webinar


def session_row(ctx: IngestContext, book: int, headers: dict[str, int], row: Row) -> bool:
    graph = ctx.graph

    def field(*names: str) -> Any:
        return pick(row, headers, *names)

    product: Any
    if book == REPORTING:
        product, on, at = "DIT", day(row.get(3)), minute(row.get(4))
        who, relation = row.get(5), "REPORTED_FOR"
    elif book == TRACKING:
        product, on, at = row.get(1), day(row.get(2)), minute(row.get(3))
        who, relation = row.get(4), "REPORTED_FOR"
    elif book == SCHEDULE:
        product, on, at = field("product"), day(field("date")), minute(field("time est", "time et", "time"))
        who, relation = field("presenter"), "SCHEDULED_FOR"
    else:
        product, on, at = "DIT", day(row.get(1)), minute(field("time est", "time", "time et"))
        who, relation = field("host"), "HOST_LISTED_FOR"

    code = product_code(product)
    if not on or not code:
        return False
    if book == SCHEDULE and (len(code) > 16 or code.startswith("SHOW")):
        return False
    if not at:
        if book in (REPORTING, TRACKING):
            graph.logs["reported rows without time"] += 1
        return False

    webinar = add_session(graph, product, on, at)
    if product_code(who) != code:
        link_presenters(ctx, who, webinar, relation)
    if book == REPORTING:
        _reported_amount(ctx, field, row, webinar, code, on, who)
    elif book == TRACKING:
        link_presenters(ctx, row.get(5), webinar, relation)
        _tracked_amount(ctx, field, webinar, code, on)
    elif book == SCHEDULE:
        _schedule_details(graph, field, webinar)
    return True


def _reported_amount(ctx: IngestContext, field: Any, row: Row, webinar: str, code: str, on: str, who: Any) -> None:
    graph = ctx.graph
    amount = cents(field("gross revenue"))
    ctx.checks.append(SessionCheck(on, clean(row.get(2)), norm(who), amount, graph.ref, webinar))
    graph.metric("reported_gross", code, on, webinar, amount)
    comment = field("comments")
    if comment:
        graph.nodes[webinar]["props"]["reportNote"] = safe(comment, 220)


def _tracked_amount(ctx: IngestContext, field: Any, webinar: str, code: str, on: str) -> None:
    graph = ctx.graph
    amount = cents(field("total rev"))
    cart, phone = cents(field("cart rev estimated")), cents(field("telesales rev estimated"))
    if amount == 0 and cart is None and phone is None:
        # A zero total with no components is an unfilled template row, not a supported zero.
        graph.logs["tracking placeholders without components"] += 1
        return
    if amount is not None and cart is not None and phone is not None and abs(amount - cart - phone) > 1:
        graph.logs["tracking component variance"] += 1
    graph.metric("tracking_total", code, on, webinar, amount)
    link_staff(graph, field("deck copywriter"), "Deck copywriter", webinar)
    link_audience(graph, webinar, field("list"))
    link_audience(graph, webinar, field("suppress", "exclude"), "EXCLUDES")


def _schedule_details(graph: KnowledgeGraph, field: Any, webinar: str) -> None:
    link_staff(graph, field("sales rep"), "Sales rep", webinar)
    link_staff(graph, field("moderator"), "Moderator", webinar)
    for column in ("lists", "email lists", "vip lists", "sms push lists"):
        link_audience(graph, webinar, field(column))
    link_audience(graph, webinar, field("suppressions"), "EXCLUDES")
    room = field("webinar room name")
    if usable(room):
        graph.edge(webinar, "IN_ROOM", graph.node("Room", safe(room)))


def mirror_row(ctx: IngestContext, row: Row) -> bool:
    """A row of the DIT import tab: a copy of the primary report, applied after every book is loaded."""
    on, at, amount = day(row.get(3)), minute(row.get(4)), cents(row.get(14))
    if not on or not at or amount is None:
        return False
    ctx.mirrors.append(MirrorRow(ctx.graph.tab, ctx.graph.ref, on, at, webinar_id("DIT", on, at), amount))
    return True
