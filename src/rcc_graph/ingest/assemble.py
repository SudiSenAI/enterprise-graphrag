"""Assemble all workbooks into one graph, in the fixed order the entity rules depend on."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.ingest.adapters.campaigns import is_reference_tab, link_session_mentions, reference_code
from rcc_graph.ingest.adapters.sales import reconcile
from rcc_graph.ingest.adapters.sessions import add_session, webinar_id
from rcc_graph.ingest.catalog import Catalog
from rcc_graph.ingest.context import IngestContext, Pseudonymizer, SheetTab
from rcc_graph.ingest.sheets import add_sheet

log = logging.getLogger(__name__)

Fetch = Callable[[int], Sequence[SheetTab]]

REQUIRED_BASES = frozenset({"ledger", "reported_gross", "tracking_total", "external_net", "daily_spend"})


class IngestError(RuntimeError):
    """The sources could not be read completely, so no graph may be published."""


def assemble(catalog: Catalog, fetch: Fetch, pseudonyms: Pseudonymizer) -> IngestContext:
    """Read every workbook and return the populated context. Any unreadable workbook aborts the build."""
    ctx = IngestContext(graph=KnowledgeGraph(), pseudonyms=pseudonyms)
    failures: list[str] = []
    for number in catalog.ingest_order:
        name = catalog.books[number].name
        try:
            tabs = fetch(number)
            _learn_codes(ctx, number, tabs)
            add_book(ctx, number, name, tabs)
        except Exception as exc:
            # Keep going: one run should report every broken workbook, not just the first.
            log.exception("workbook failed", extra={"book": number})
            failures.append(f"B{number:02} {name}: {type(exc).__name__}: {str(exc)[:155]}")
            continue
        log.info(
            "workbook mapped",
            extra={"book": number, "tabs": len(tabs), "rows": sum(len(t.rows) for t in tabs)},
        )
    if failures:
        raise IngestError("Workbooks could not be ingested: " + "; ".join(failures))
    finish(ctx)
    _check_finance_inputs(ctx.graph)
    return ctx


def _learn_codes(ctx: IngestContext, book: int, tabs: Sequence[SheetTab]) -> None:
    """Product codes come from the two directory tabs before any row of the workbook is read."""
    for tab in tabs:
        if is_reference_tab(book, tab.title):
            for _, row in tab.rows[1:]:
                code = reference_code(book, row)
                if code and code.isalnum():
                    ctx.codes.add(code)


def add_book(ctx: IngestContext, book: int, name: str, tabs: Sequence[SheetTab]) -> None:
    graph = ctx.graph
    graph.domain = "Aurora" if book == 3 else "Company"
    graph.ref = f"B{book:02}"
    dataset = graph.node("Dataset", graph.domain)
    ctx.workbook = graph.node("Workbook", name, key=graph.ref, book=book)
    graph.edge(dataset, "INCLUDES", ctx.workbook)
    if not tabs:
        raise IngestError(f"No worksheets returned for {name}")
    for index, tab in enumerate(tabs, 1):
        add_sheet(ctx, book, index, tab)


def finish(ctx: IngestContext) -> None:
    """Cross-workbook links that need every book to be loaded first."""
    graph = ctx.graph
    graph.domain = "Company"
    for mirror in ctx.mirrors:
        graph.tab, graph.ref = mirror.tab, mirror.ref
        webinar = mirror.webinar
        if webinar not in graph.nodes:
            webinar = add_session(graph, "DIT", mirror.day, mirror.time)
        graph.metric("gross_copy", "DIT", mirror.day, webinar, mirror.amount)
    ctx.mirrors.clear()
    reconcile(ctx)
    link_session_mentions(ctx, webinar_id)
    log.info("sources assembled", extra={"tabs": len(graph.tabs), "checks": dict(graph.logs)})


def _check_finance_inputs(graph: KnowledgeGraph) -> None:
    missing = REQUIRED_BASES - {measure["basis"] for measure in graph.measures}
    if missing:
        raise IngestError(f"Missing finance sources {sorted(missing)}. Check for renamed tabs or headers.")
    if not graph.logs["gross formula reproduced"]:
        raise IngestError("No reported session reconciles with the sales ledger. Check the ledger columns.")
