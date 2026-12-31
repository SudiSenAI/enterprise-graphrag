"""Admit model claims only when they are grounded in the source text and legal in the ontology."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from pydantic import ValidationError

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.core.ontology import is_legal
from rcc_graph.core.text import hashid, norm, safe
from rcc_graph.extraction.schemas import Passage, TextFeature
from rcc_graph.ingest.vocabulary import usable

log = logging.getLogger(__name__)
Job = dict[str, Any]
Claim = dict[str, Any]
Extractor = Callable[[Job], Claim]

_ECHOED_PROMPT = {"exact phrase", "unknown", "null", "none", "n/a", "empty"}
_HEDGED = re.compile(r"\b(?:not|never|didn't|no longer|might|maybe|could|if)\b", re.I)
_FEATURE_TARGETS = {
    "request": ("Capability", "REQUESTS"),
    "change": ("Control", "CHANGES"),
    "issue": ("Issue", "REPORTS"),
}
# What a model or its output parser can legitimately raise for one bad passage.
_BAD_OUTPUT = (ValueError, TypeError, KeyError, ValidationError)

_VALIDATED, _REJECTED, _INVALID = "LLM validated records", "LLM rejected or abstained", "LLM invalid output"


class ClaimCache(Protocol):
    def get(self, key: str) -> Claim | None: ...
    def put(self, key: str, claim: Claim) -> None: ...


def span(needle: str, text: str) -> str:
    """The exact words as they appear in ``text``, or "" when they do not."""
    if not needle or len(needle) < 3 or needle.lower() in _ECHOED_PROMPT:
        return ""
    match = re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", text, re.I)
    return match[0] if match else ""


def apply_claim(graph: KnowledgeGraph, job: Job, claim: Claim) -> int:
    """Add the grounded parts of one claim. Returns how many facts were accepted."""
    graph.ref, graph.domain = job["ref"], job["domain"]
    if job["kind"] == "prose":
        return _apply_passage(graph, job, Passage.model_validate(claim))
    return _apply_feature(graph, job, TextFeature.model_validate(claim))


def _apply_feature(graph: KnowledgeGraph, job: Job, claim: TextFeature) -> int:
    text, origin = job["text"], job["source"]
    name, system = span(claim.feature, text), span(claim.system, text)
    if not name or not usable(name):
        return 0
    label, relation = _FEATURE_TARGETS[job["kind"]]
    target = graph.node(label, name)
    graph.edge(origin, relation, target, "llm", text)
    accepted = 1
    names_a_system = system and norm(system) != norm(name) and usable(system) and len(system) < 55
    if label in ("Capability", "Control") and names_a_system:
        graph.edge(target, "AFFECTS", graph.node("Tool", system), "llm", text)
        accepted += 1
    return accepted


def _apply_passage(graph: KnowledgeGraph, job: Job, claim: Passage) -> int:
    text, document = job["text"], job["source"]
    accepted = 0
    for mention in claim.entities:
        found = span(mention.name, text)
        if found and usable(found):
            graph.edge(document, "MENTIONS", graph.node(mention.label, found), "llm", found)
            accepted += 1
    for link in claim.relationships:
        a, b = link.source, link.target
        quote = span(link.quote, text)
        grounded = quote and span(a.name, quote) and span(b.name, quote) and norm(a.name) != norm(b.name)
        if not is_legal(a.label, link.predicate, b.label) or not grounded or _HEDGED.search(quote):
            continue
        source, target = graph.node(a.label, safe(a.name)), graph.node(b.label, safe(b.name))
        graph.edge(document, "MENTIONS", source, "llm", quote)
        graph.edge(document, "MENTIONS", target, "llm", quote)
        graph.edge(source, link.predicate, target, "llm", quote)
        accepted += 1
    return accepted


def enrich(graph: KnowledgeGraph, extractors: Mapping[str, Extractor], cache: ClaimCache, limit: int = 0) -> None:
    """Run every queued passage through the models, in order, until one yields a grounded fact.

    Each result, including a rejected one, is cached by (model, kind, text). An interrupted
    run therefore resumes where it stopped, and an unchanged passage is never recomputed.
    """
    jobs = graph.jobs[:limit] if limit else graph.jobs
    for number, job in enumerate(jobs, 1):
        outcome = ""
        for model, extract in extractors.items():
            outcome = _try_model(graph, model, extract, job, cache)
            if outcome == _VALIDATED:
                break
        graph.logs[outcome] += 1
        if number % 25 == 0:
            log.info("extraction progress", extra={"done": number, "total": len(jobs)})
    if len(graph.jobs) > len(jobs):
        log.warning("model call limit reached", extra={"deferred": len(graph.jobs) - len(jobs)})
    graph.domain = "Company"


def _try_model(graph: KnowledgeGraph, model: str, extract: Extractor, job: Job, cache: ClaimCache) -> str:
    key = hashid(model, job["kind"], job["text"])
    claim = cache.get(key)
    if claim is None:
        try:
            claim = extract(job)
        except _BAD_OUTPUT as error:
            claim = {"error": type(error).__name__}
        cache.put(key, claim)
    if "error" in claim:
        return _INVALID
    try:
        return _VALIDATED if apply_claim(graph, job, claim) else _REJECTED
    except _BAD_OUTPUT:
        return _INVALID
