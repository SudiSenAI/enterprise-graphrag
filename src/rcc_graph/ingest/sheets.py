"""Walk one worksheet: choose its adapter, keep row evidence, and count what was mapped."""

from __future__ import annotations

from rcc_graph.core.records import TabRecord
from rcc_graph.core.text import cents, day, keytext
from rcc_graph.ingest.adapters.campaigns import CalendarState, campaign_row
from rcc_graph.ingest.adapters.entities import link_product
from rcc_graph.ingest.adapters.operations import operations_row
from rcc_graph.ingest.adapters.sales import ledger_row
from rcc_graph.ingest.adapters.sessions import mirror_row, session_row
from rcc_graph.ingest.context import IngestContext, Row, SheetTab
from rcc_graph.ingest.evidence import BlockWriter, contact_columns, source_line
from rcc_graph.ingest.vocabulary import MONTHS, header_map, pick, product_code, tab_mode

_HEADERLESS = {"changelog", "2026 bible matrix", "2025 bible matrix archive", "2025 sms matrix archive"}


def _header_row(book: int, tab: str, mode: str) -> int:
    if tab in _HEADERLESS or book == 10:
        return 0
    if (book == 1 and tab == "summary webinar stats") or mode == "Gross mirror":
        return 4
    if book == 8 and mode == "Daily KPIs":
        return 3
    if book == 15 and tab == "sms schedule":
        return 2
    return 1


def add_sheet(ctx: IngestContext, book: int, index: int, sheet: SheetTab) -> None:
    graph = ctx.graph
    tab_key = keytext(sheet.title)
    mode = tab_mode(book, sheet.title)
    if book == 5 and tab_key == "dit import":
        mode = "Gross mirror"
    locator = f"B{book:02}.T{index:03}"
    graph.ref = locator
    record = TabRecord(
        book=book,
        tab=index,
        name=sheet.title,
        visibility=sheet.visibility,
        rows=len(sheet.rows),
        locator=locator,
        url=sheet.url,
        adapter=mode,
    )
    tab = graph.node(
        "Worksheet",
        sheet.title,
        key=locator,
        visibility=sheet.visibility,
        adapter=mode,
        records=len(sheet.rows),
        locator=locator,
    )
    graph.tab = tab
    graph.edge(ctx.workbook, "HAS_TAB", tab)

    header_index = _header_row(book, tab_key, mode)
    headers = header_map(next((row for i, row in sheet.rows[:8] if i == header_index), {}))
    withheld = contact_columns(headers)
    blocks = BlockWriter(graph, tab, locator, sheet.title)
    calendar = CalendarState()

    for i, row in sheet.rows:
        graph.ref = f"{locator}.R{i}"
        blocks.add(i, source_line(book, tab_key, withheld, row, i))
        if i <= header_index:
            continue
        mapped = _dispatch(ctx, book, tab_key, mode, headers, row, i, calendar)
        if not mapped and book != 3:
            mapped = _exact_product(ctx, tab, headers, row)
        if mapped:
            record.modeled += 1
    blocks.flush()
    record.blocks = blocks.count
    graph.tabs[locator] = record.model_dump()
    graph.nodes[tab]["props"]["modeledRows"] = record.modeled


def _dispatch(
    ctx: IngestContext,
    book: int,
    tab: str,
    mode: str,
    headers: dict[str, int],
    row: Row,
    index: int,
    calendar: CalendarState,
) -> bool:
    if mode == "Gross mirror":
        return mirror_row(ctx, row)
    if mode == "Sales":
        return ledger_row(ctx, tab, row)
    if mode == "Daily KPIs":
        return _daily_kpis(ctx, tab, headers, row)
    if mode == "Events":
        return session_row(ctx, book, headers, row)
    if mode in ("Calendar", "Campaigns") or (book == 5 and tab == "legend"):
        return campaign_row(ctx, book, tab, headers, row, index, calendar)
    if mode in ("Operations", "Planning"):
        return operations_row(ctx, book, tab, row, index)
    return False


def _daily_kpis(ctx: IngestContext, tab: str, headers: dict[str, int], row: Row) -> bool:
    """Net revenue and spend, only for rows whose date belongs to the month named by the tab."""
    on = day(row.get(1))
    if not on or on[:4] != tab[-4:] or MONTHS.get(tab.split()[0]) != int(on[5:7]):
        return False
    mapped = False
    for basis, column in (("daily_spend", "daily spend"), ("external_net", "net rev")):
        amount = cents(pick(row, headers, column))
        if amount is not None:
            ctx.graph.metric(basis, "DIT", on, "DIT|" + on, amount)
            mapped = True
    return mapped


def _exact_product(ctx: IngestContext, tab: str, headers: dict[str, int], row: Row) -> bool:
    """A row without a business mapping still records an exact, already-known product code."""
    mapped = False
    for column in ("product", "product code", "sku", "product sku"):
        code = product_code(pick(row, headers, column))
        if code and code in ctx.codes:
            ctx.graph.edge(tab, "CONTAINS", link_product(ctx.graph, code))
            mapped = True
    return mapped
