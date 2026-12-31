"""The fixed set of source workbooks and links back to their cells."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from typing import Any
from urllib.parse import quote


@dataclass(frozen=True)
class Book:
    number: int
    name: str
    spreadsheet_id: str

    @property
    def url(self) -> str:
        return f"https://docs.google.com/spreadsheets/d/{self.spreadsheet_id}/edit"


@dataclass(frozen=True)
class Catalog:
    books: Mapping[int, Book]
    ingest_order: tuple[int, ...]
    known_gids: Mapping[tuple[int, str], int]

    def source_url(self, tabs: Mapping[str, Mapping[str, Any]], ref: str) -> str:
        """Deep link for an evidence locator such as B01.T003.R7, or "" when there is no sheet."""
        locator, _, position = ref.partition(".R")
        tab = tabs.get(locator)
        if not tab:
            return ""
        book = self.books[tab["book"]]
        cell = re.fullmatch(r"(\d+)([A-Z]*)", position)
        target = ((cell[2] or "A") + cell[1]) if cell else "A1"
        gid_in_url = re.search(r"#gid=(\d+)", tab["url"])
        gid = gid_in_url[1] if gid_in_url else self.known_gids.get((tab["book"], tab["name"]))
        if gid is not None:
            return f"{book.url}#gid={gid}&range={target}"
        escaped = tab["name"].replace("'", "''")
        return f"{book.url}#range=" + quote(f"'{escaped}'!{target}", safe="!")


@lru_cache(maxsize=1)
def load_catalog() -> Catalog:
    raw = json.loads(files("rcc_graph.ingest").joinpath("sources.json").read_text(encoding="utf-8"))
    books = {
        int(number): Book(int(number), entry["name"], entry["spreadsheet_id"]) for number, entry in raw["books"].items()
    }
    order = tuple(raw["ingest_order"])
    if sorted(order) != sorted(books) or len({b.spreadsheet_id for b in books.values()}) != len(books):
        raise ValueError("sources.json must list each workbook exactly once")
    gids = {}
    for key, gid in raw["known_gids"].items():
        number, _, title = key.partition("/")
        gids[int(number), title] = gid
    return Catalog(books=books, ingest_order=order, known_gids=gids)
