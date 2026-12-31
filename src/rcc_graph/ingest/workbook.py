"""Parse an exported .xlsx, keeping hidden tabs and original coordinates."""

from __future__ import annotations

import io
from collections.abc import Iterable, Iterator, Sequence
from typing import Any

from openpyxl import load_workbook

from rcc_graph.core.text import keytext
from rcc_graph.ingest.catalog import Book
from rcc_graph.ingest.context import Rows, SheetTab

_ERRORS = ("#N/A", "#REF!", "#VALUE!", "#DIV/0!", "#NAME?", "#NULL!", "#NUM!")


class TabMismatch(ValueError):
    """The export does not line up with the live tab list, so locators would be wrong."""


def as_rows(values: Iterable[Sequence[Any]]) -> Rows:
    rows: Rows = []
    for index, cells in enumerate(values, 1):
        row = {
            column: value
            for column, value in enumerate(cells, 1)
            if value is not None and str(value).strip() and not (isinstance(value, str) and value.startswith(_ERRORS))
        }
        if row:
            rows.append((index, row))
    return rows


def tab_url(book: Book, sheet_id: int | None = None) -> str:
    return book.url if sheet_id is None else f"{book.url}#gid={sheet_id}"


def visibility(properties: dict[str, Any]) -> str:
    return "hidden" if properties.get("hidden") else "visible"


def read_xlsx(raw: bytes, book: Book, live_tabs: Sequence[dict[str, Any]] | None = None) -> Iterator[SheetTab]:
    """Yield every worksheet. ``live_tabs`` restores titles that Excel truncates to 31 characters."""
    workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
    try:
        if live_tabs is not None and len(workbook.worksheets) != len(live_tabs):
            raise TabMismatch("Worksheet count changed")
        for index, sheet in enumerate(workbook.worksheets):
            sheet.reset_dimensions()
            if live_tabs is None:
                yield SheetTab(sheet.title, sheet.sheet_state, as_rows(sheet.values), tab_url(book))
                continue
            live = live_tabs[index]
            exported, actual = keytext(sheet.title), keytext(live["title"])
            if exported[:20] != actual[:20] and not actual.startswith(exported):
                raise TabMismatch(f"Tab order changed at position {index + 1}")
            yield SheetTab(
                live["title"], visibility(live), as_rows(sheet.values), tab_url(book, live.get("sheetId", 0))
            )
    finally:
        workbook.close()
