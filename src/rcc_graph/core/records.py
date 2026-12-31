"""Validated records that cross module, file or service boundaries."""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from rcc_graph.core.ontology import KINDS, RESERVED_PROPERTIES

Domain = Literal["Company", "Aurora"]
Basis = Literal[
    "reported_gross",
    "tracking_total",
    "ledger",
    "external_net",
    "daily_spend",
    "recomputed_gross",
    "gross_copy",
]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EmployeeAssignment(Record):
    employee: str = Field(min_length=2, max_length=62)
    role: Literal[
        "Brand manager",
        "Broadcaster",
        "Copywriter",
        "Moderator",
        "Sales rep",
        "Developer",
        "Journey owner",
        "Deck copywriter",
        "Owner",
    ]
    work_id: str
    evidence: str


class Campaign(Record):
    channel: Literal["Email", "SMS", "Push"]
    title: str = Field(min_length=1, max_length=180)
    scheduled_date: date | None = None
    status: str = ""
    audience: str = ""
    suppression: str = ""
    evidence: str


class Transaction(Record):
    buyer_key: str = Field(pattern=r"^[a-f0-9]{32}$")
    purchase_date: date
    product: str
    amount_cents: int
    currency: Literal["USD"] = "USD"
    evidence: str


class Metric(Record):
    basis: Basis
    product: str
    day: date
    event_key: str
    amount_cents: int
    evidence: str
    currency: Literal["USD"] = "USD"


class TabRecord(Record):
    book: int
    tab: int
    name: str
    visibility: str
    rows: int
    locator: str
    adapter: str
    url: str = ""
    modeled: int = 0
    blocks: int = 0


class GraphNode(Record):
    id: str = Field(pattern="^[a-f0-9]{32}$")
    kind: str
    name: str = Field(min_length=1, max_length=250)
    domain: Domain
    ref: str
    props: dict[str, str | int | float | bool] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _known_label_and_properties(self) -> GraphNode:
        if self.kind not in KINDS or self.props.keys() & RESERVED_PROPERTIES:
            raise ValueError("Invalid label or reserved property")
        if any(not re.fullmatch(r"[a-z][A-Za-z0-9_]{0,40}", key) for key in self.props):
            raise ValueError("Invalid property name")
        return self


class Link(Record):
    a: str
    rel: str
    b: str
    ref: str
    method: Literal["column", "rule", "llm", "calculated"] = "column"
    quote: str = ""
