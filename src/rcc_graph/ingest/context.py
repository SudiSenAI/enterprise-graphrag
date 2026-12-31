"""Transient state shared by the adapters while one graph is being assembled."""

from __future__ import annotations

import hashlib
import hmac
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.core.text import norm

Row = dict[int, Any]  # 1-based column number -> cell value; empty cells are absent
Rows = list[tuple[int, Row]]  # 1-based row number -> row; empty rows are absent

SEED_CODES = frozenset(
    "DIT APB EFA IRIS IRA OME TDL JKT CHA TIMCHA TSVC MPB PQT SCS ZDM POP CFS TMT TWW TWK STA MTS MIA PSI MMT".split()
)


class SheetTab(NamedTuple):
    title: str
    visibility: str
    rows: Rows
    url: str


class SessionCheck(NamedTuple):
    """One row of the reporting tab, kept so its gross can be recomputed from the ledger."""

    day: str
    session: str
    speaker: str
    amount: int | None
    ref: str
    webinar: str


class MirrorRow(NamedTuple):
    tab: str
    ref: str
    day: str
    time: str
    webinar: str
    amount: int


class Pseudonymizer:
    """Keyed one-way mapping from a customer email to a stable pseudonym.

    The same RCC_CUSTOMER_KEY must be used forever: a new key changes every
    Customer and Sale node ID.
    """

    def __init__(self, customer_key: str) -> None:
        if not customer_key:
            raise ValueError("A customer key is required to ingest sales records")
        self._secret = hashlib.sha256(customer_key.encode()).digest()

    def key(self, email: Any) -> str:
        address = norm(email)
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address):
            return ""
        return hmac.new(self._secret, address.encode(), hashlib.sha256).hexdigest()[:32]


# (buyer pseudonym, day, time, offer)
BillingKey = tuple[str, str, str, str]
# (webinar day, session label, speaker)
AttributionKey = tuple[str, str, str]


@dataclass
class IngestContext:
    graph: KnowledgeGraph
    pseudonyms: Pseudonymizer
    codes: set[str] = field(default_factory=lambda: set(SEED_CODES))
    workbook: str = ""
    checks: list[SessionCheck] = field(default_factory=list)
    attribution: dict[AttributionKey, list[tuple[int, str, str]]] = field(default_factory=lambda: defaultdict(list))
    billing: dict[BillingKey, list[tuple[str, str, int | None]]] = field(default_factory=lambda: defaultdict(list))
    sales_to_match: list[tuple[BillingKey, str, int]] = field(default_factory=list)
    mirrors: list[MirrorRow] = field(default_factory=list)
    # SMS campaigns that name a session: (campaign, day, time, ref)
    session_mentions: list[tuple[str, str, str, str]] = field(default_factory=list)
