"""Bounded, contact-free row evidence kept for every tab."""

from __future__ import annotations

import re
from collections.abc import Set
from typing import Any

from openpyxl.utils import get_column_letter

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.core.text import REDACTED, clean, safe
from rcc_graph.ingest.context import Row

_CONTACT_HEADER = re.compile(
    r"\b(?:email address|phone number|mobile number|contact|full name|first name|last name|account code|invoice"
    r"|uuid|user id|address|password|token|key|customer id|ip address)\b"
)
_CONTACT_NAMES = {"name", "email", "phone", "customer", "identifier", "zip"}
_ERROR_VALUES = {REDACTED, "#N/A", "#REF!", "#VALUE!", "#DIV/0!"}

_MAX_BLOCK_ROWS = 40
_MAX_BLOCK_CHARS = 6000


def contact_columns(headers: dict[str, int]) -> set[int]:
    return {column for key, column in headers.items() if _CONTACT_HEADER.search(key) or key in _CONTACT_NAMES}


def source_line(book: int, tab: str, withheld: Set[int], row: Row, index: int) -> str:
    if book == 12:
        return f"Row {index} · infrastructure review record (details withheld)"
    if book == 1 and tab in ("recurly data", "purchase data", "breakdown sales"):
        # Allow-list: these tabs hold customer contact details in the other columns.
        columns = (4, 7, 10, 13, 16) if tab == "breakdown sales" else (1, 4, 5)
        return " | ".join(f"{get_column_letter(c)} {safe(row[c], 60)}" for c in columns if c in row)
    if book == 4 and tab in {"short long code directory", "sms list directory"}:
        return f"Row {index} · SMS directory"
    cells = []
    for column, value in row.items():
        if column in withheld or not clean(value) or isinstance(value, bool):
            continue
        text = safe(value, 140)
        if text not in _ERROR_VALUES:
            cells.append(f"{get_column_letter(column)}={text}")
    return " | ".join(cells)[:680]


class BlockWriter:
    """Groups consecutive rows of one tab into SourceBlock nodes."""

    def __init__(self, graph: KnowledgeGraph, tab: str, locator: str, title: str) -> None:
        self._graph, self._tab, self._locator, self._title = graph, tab, locator, title
        self._lines: list[tuple[int, str]] = []
        self._chars = 0
        self.count = 0

    def add(self, index: int, line: str) -> None:
        if self._chars + len(line) > _MAX_BLOCK_CHARS or len(self._lines) >= _MAX_BLOCK_ROWS:
            self.flush()
            self._chars = 0
        self._lines.append((index, line or "(no retained fields)"))
        self._chars += len(line) + 10

    def flush(self) -> None:
        if not self._lines:
            return
        graph = self._graph
        first, last = self._lines[0][0], self._lines[-1][0]
        row_ref, graph.ref = graph.ref, f"{self._locator}.R{first}"
        props: dict[str, Any] = {
            "excerpt": "\n".join(f"{index} {line}" for index, line in self._lines),
            "firstRow": first,
            "lastRow": last,
        }
        block = graph.node("SourceBlock", f"{self._title} · rows {first}–{last}", key=graph.ref, **props)
        graph.edge(self._tab, "HAS_BLOCK", block)
        graph.ref = row_ref
        self.count += 1
        self._lines.clear()
