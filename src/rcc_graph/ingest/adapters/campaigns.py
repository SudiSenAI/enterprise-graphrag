"""Broadcast jobs, campaign ownership, journeys, copy and the weekly email calendar."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from openpyxl.utils import get_column_letter

from rcc_graph.core.records import Campaign
from rcc_graph.core.text import clean, day, hashid, keytext, minute, norm, safe
from rcc_graph.ingest.adapters.entities import link_audience, link_presenters, link_product, link_staff
from rcc_graph.ingest.context import IngestContext, Row
from rcc_graph.ingest.vocabulary import pick, product_code, products_mentioned, usable

_NOT_A_SEND = {
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "no send", "off",
}  # fmt: skip


@dataclass
class CalendarState:
    """Header information carried down a weekly calendar tab."""

    days: dict[int, str] = field(default_factory=dict)
    list_column: int | None = None


def add_campaign(
    ctx: IngestContext,
    channel: str,
    name: Any,
    on: str = "",
    at: str = "",
    status: Any = "",
    targets: Iterable[Any] = (),
    excluded: Any = "",
    staff: Iterable[tuple[Any, str]] = (),
    label: Any = "",
    product: Any = "",
    fmt: Any = "",
    key: str | None = None,
) -> str:
    if not usable(name):
        return ""
    graph = ctx.graph
    targets = list(targets)
    record = Campaign.model_validate(
        {
            "channel": channel,
            "title": safe(name, 180),
            "scheduled_date": on or None,
            "status": safe(status, 75),
            "audience": safe(next((t for t in targets if t), ""), 150),
            "suppression": safe(excluded, 145),
            "evidence": graph.ref,
        }
    )
    uid = graph.source(
        channel + "Campaign",
        record.title,
        key=key or graph.ref,
        day=on,
        time=at,
        status=record.status,
        audience=record.audience,
        suppression=record.suppression,
        format=safe(fmt, 35),
    )
    for people, role in staff:
        link_staff(graph, people, role, uid)
    for target in targets:
        link_audience(graph, uid, target)
    link_audience(graph, uid, excluded, "EXCLUDES")
    if usable(label):
        graph.edge(uid, "HAS_LABEL", graph.node("CampaignLabel", safe(label, 120)))
    explicit = product_code(product)
    for code in [explicit] if explicit else products_mentioned(ctx.codes, name):
        graph.edge(uid, "PROMOTES", link_product(graph, code), "column" if product else "rule")
    return uid


def campaign_row(
    ctx: IngestContext, book: int, tab: str, headers: dict[str, int], row: Row, index: int, state: CalendarState
) -> bool:
    if "template" in tab:
        return False
    if book == 10:
        return _calendar(ctx, row, index, state)
    if tab == "promo reference guide" or (book == 5 and tab == "legend"):
        return _product_reference(ctx, book, row)
    handler = _TAB_HANDLERS.get(tab)
    if handler:
        return handler(ctx, row)
    if "bible matrix" in tab:
        return _bible_matrix(ctx, row)
    if "sms" in tab or "notifications" in tab:
        return _message_by_header(ctx, book, tab, headers, row)
    return False


def _calendar(ctx: IngestContext, row: Row, index: int, state: CalendarState) -> bool:
    """Weekly matrix: days run across, audiences run down, and each filled cell is a planned send."""
    days = {
        column: day(value)
        for column, value in row.items()
        if isinstance(value, date) or (isinstance(value, str) and re.match(r"^\d{1,4}[-/]\d", value) and day(value))
    }
    if days and index < 8:
        state.days = days
        return False
    for column, value in row.items():
        if norm(value) == "list":
            state.list_column = column
    list_column = state.list_column
    audience = row.get(list_column, "") if list_column else ""
    if not list_column or not usable(audience) or norm(audience) == "list":
        return False
    graph = ctx.graph
    found = False
    for column, on in state.days.items():
        promo = row.get(column, "")
        if column <= list_column or not usable(promo) or norm(promo) in _NOT_A_SEND:
            continue
        # One plan per date and promo, with one TARGETS edge per audience row that lists it.
        row_ref = graph.ref
        graph.ref += get_column_letter(column)
        added = add_campaign(
            ctx,
            "Email",
            promo,
            on,
            status="Planned calendar",
            targets=[audience],
            key=hashid("macro", on, norm(promo)),
        )
        found = bool(added) or found
        graph.ref = row_ref
    return found


def _product_reference(ctx: IngestContext, book: int, row: Row) -> bool:
    """Code directory: book 4 carries ownership, book 5 carries the tracking name."""
    graph = ctx.graph
    is_guide = book == 4
    code = reference_code(book, row)
    if not code:
        return False
    title = row.get(5 if is_guide else 2, "")
    brand = row.get(1 if is_guide else 3, "")
    ctx.codes.add(code)
    product = link_product(graph, code)
    graph.edge(graph.tab, "CONTAINS", product)
    if usable(title):
        graph.nodes[product]["props"]["catalogName" if is_guide else "trackingName"] = safe(title, 110)
    if usable(brand):
        graph.edge(product, "BELONGS_TO", graph.node("Brand", safe(brand)))
    if is_guide:
        link_staff(graph, row.get(2, ""), "Brand manager", product)
        link_staff(graph, row.get(3, ""), "Copywriter", product)
    return True


def reference_code(book: int, row: Row) -> str:
    return product_code(clean(row.get(4 if book == 4 else 1)).split(" (")[0])


def _journey(ctx: IngestContext, row: Row) -> bool:
    name = row.get(1, "")
    if not usable(name):
        return False
    graph = ctx.graph
    journey = graph.source(
        "Journey",
        safe(name),
        key=norm(name),
        status=safe(row.get(4)),
        activeFrom=day(row.get(6)),
        modified=day(row.get(7)),
    )
    link_staff(graph, row.get(2), "Journey owner", journey)
    if usable(row.get(3)):
        graph.edge(journey, "PART_OF", graph.node("Project", safe(row.get(3))))
    _promote_mentions(ctx, journey, name)
    return True


def _campaign_labels(ctx: IngestContext, row: Row) -> bool:
    graph = ctx.graph
    for column in (2, 5):
        value = row.get(column)
        if usable(value):
            label = graph.node("CampaignLabel", safe(value))
            for code in products_mentioned(ctx.codes, value):
                graph.edge(label, "IDENTIFIES", link_product(graph, code), "rule")
    return True


def _copy(ctx: IngestContext, row: Row) -> bool:
    title = row.get(2)
    if not usable(title):
        return False
    creative = ctx.graph.source("Creative", safe(title))
    link_staff(ctx.graph, row.get(1), "Copywriter", creative)
    _promote_mentions(ctx, creative, title)
    return True


def _changelog(ctx: IngestContext, row: Row) -> bool:
    text = row.get(3)
    if not clean(text):
        return False
    change = ctx.graph.source("Change", safe(text, 170), day=day(row.get(1)), category=safe(row.get(2), 60))
    ctx.graph.task("change", change, text)
    return True


def _bible_matrix(ctx: IngestContext, row: Row) -> bool:
    on = day(row.get(7))
    if not on or not usable(row.get(9)):
        return False
    return bool(
        add_campaign(
            ctx,
            "SMS" if norm(row.get(17)) == "sms" else "Email",
            row.get(9),
            on,
            minute(row.get(8)),
            status=row.get(3, ""),
            targets=[row.get(11, ""), row.get(12, ""), row.get(13, "")],
            excluded=row.get(14, ""),
            staff=[(row.get(2, ""), "Brand manager"), (row.get(5, ""), "Broadcaster")],
            label=row.get(15, ""),
            fmt=row.get(17, ""),
        )
    )


def _push(ctx: IngestContext, row: Row) -> bool:
    return bool(
        add_campaign(
            ctx,
            "Push",
            row.get(11) or row.get(12, ""),
            day(row.get(1)),
            minute(row.get(5)),
            status=row.get(4, ""),
            targets=[row.get(15, "")],
            excluded=row.get(16, ""),
            staff=[(row.get(2, ""), "Brand manager"), (row.get(3, ""), "Broadcaster")],
            label=row.get(17, ""),
            product=row.get(6, ""),
        )
    )


def _email_kpis(ctx: IngestContext, row: Row) -> bool:
    return bool(
        add_campaign(
            ctx,
            "Email",
            row.get(3, ""),
            day(row.get(1)),
            minute(row.get(2)),
            targets=[row.get(4, "")],
            status="KPI record",
        )
    )


def _sms_archive_2025(ctx: IngestContext, row: Row) -> bool:
    return bool(
        add_campaign(
            ctx,
            "SMS",
            row.get(6, ""),
            day(row.get(1)),
            minute(row.get(5)),
            status=row.get(3, ""),
            targets=[row.get(8, "")],
            excluded=row.get(9, ""),
            staff=[(row.get(2, ""), "Brand manager"), (row.get(4, ""), "Broadcaster")],
            label=row.get(10, ""),
        )
    )


def _dit_sms(ctx: IngestContext, row: Row) -> bool:
    """Columns A and B hold the session; column D holds the send time. They are not the same event."""
    on, session_time = day(row.get(1)), minute(row.get(2))
    campaign = add_campaign(ctx, "SMS", row.get(5, ""), on, minute(row.get(4)), targets=[row.get(6, "")], product="DIT")
    if campaign and on and session_time:
        ctx.session_mentions.append((campaign, on, session_time, ctx.graph.ref))
    return bool(campaign)


def _message_by_header(ctx: IngestContext, book: int, tab: str, headers: dict[str, int], row: Row) -> bool:
    def column(*names: str) -> Any:
        return pick(row, headers, *names)

    campaign = add_campaign(
        ctx,
        "SMS" if "sms" in tab else "Push",
        column("message", "promo", "body copy", "title"),
        day(column("date") or row.get(1, "")),
        minute(column("send time", "time")),
        status=column("status"),
        targets=[column("list", "segment")],
        excluded=column("suppression", "supp"),
        staff=[(column("brand manager"), "Brand manager"), (column("broadcaster"), "Broadcaster")],
        label=column("campaign label"),
        product="DIT" if book == 15 else "",
    )
    if campaign:
        link_presenters(ctx, column("speaker"), campaign, "FEATURED_IN")
    return bool(campaign)


def _promote_mentions(ctx: IngestContext, work: str, text: Any) -> None:
    for code in products_mentioned(ctx.codes, text):
        ctx.graph.edge(work, "PROMOTES", link_product(ctx.graph, code), "rule")


_TAB_HANDLERS: dict[str, Callable[[IngestContext, Row], bool]] = {
    "journey tracker": _journey,
    "campaign labels": _campaign_labels,
    "2026 copy": _copy,
    "changelog": _changelog,
    "mobile app push": _push,
    "sttlive email kpis": _email_kpis,
    "2025 sms matrix archive": _sms_archive_2025,
    "dit sms": _dit_sms,
    "dit sms archive": _dit_sms,
}


def link_session_mentions(ctx: IngestContext, webinar_id: Callable[[str, str, str], str]) -> None:
    """Connect DIT SMS campaigns to sessions that some workbook actually recorded."""
    graph = ctx.graph
    for campaign, on, at, ref in ctx.session_mentions:
        webinar = webinar_id("DIT", on, at)
        if webinar in graph.nodes:
            graph.ref = ref
            graph.edge(campaign, "ABOUT", webinar, "rule")
    ctx.session_mentions.clear()


def is_reference_tab(book: int, title: str) -> bool:
    return keytext(title) == {5: "legend", 4: "promo reference guide"}.get(book)
