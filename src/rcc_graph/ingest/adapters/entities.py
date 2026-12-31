"""Entities that several adapters create the same way."""

from __future__ import annotations

from typing import Any

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.core.records import EmployeeAssignment
from rcc_graph.core.text import REDACTED, safe
from rcc_graph.ingest.context import IngestContext
from rcc_graph.ingest.vocabulary import is_person, product_code, split_people, usable

ROLE_RELATIONS = {
    "Brand manager": "MANAGES",
    "Broadcaster": "BROADCASTS",
    "Copywriter": "WRITES_COPY_FOR",
    "Sales rep": "SELLS",
    "Moderator": "MODERATES",
    "Journey owner": "OWNS",
    "Developer": "SUPPORTS",
    "Deck copywriter": "WRITES_DECK_FOR",
    "Owner": "OWNS",
}


def link_product(graph: KnowledgeGraph, value: Any) -> str:
    code = product_code(value)
    return graph.node("Product", code) if code else ""


def link_staff(graph: KnowledgeGraph, value: Any, role: str, work: str) -> None:
    for name in split_people(value):
        if not is_person(name) or not work:
            continue
        record = EmployeeAssignment.model_validate(
            {"employee": name, "role": role, "work_id": work, "evidence": graph.ref}
        )
        single_word = len(name.split()) < 2
        person = graph.node(
            "Employee",
            record.employee,
            identity="observed staff label, unverified alias" if single_word else "source name",
        )
        graph.edge(person, ROLE_RELATIONS[role], work)
        graph.edge(person, "RESPONSIBLE_FOR", graph.node("Responsibility", role), "rule")


def link_presenters(ctx: IngestContext, value: Any, target: str, relation: str) -> None:
    for name in split_people(value):
        if is_person(name) and name.upper() not in ctx.codes:
            ctx.graph.edge(ctx.graph.node("Presenter", name), relation, target)


def link_audience(graph: KnowledgeGraph, work: str, value: Any, relation: str = "TARGETS") -> None:
    label = safe(value, 170)
    if usable(label) and REDACTED not in label:
        graph.edge(work, relation, graph.node("Audience", label))
