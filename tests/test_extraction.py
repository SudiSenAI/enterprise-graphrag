from __future__ import annotations

import pytest

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.extraction.claims import apply_claim, enrich, span
from tests.conftest import MemoryCache


def graph_with_job(kind: str = "change", text: str = "Moved the audience list to the new sync tool") -> KnowledgeGraph:
    graph = KnowledgeGraph()
    graph.ref = "B04.T001.R1"
    label = {"change": "Change", "request": "FeatureRequest", "issue": "Priority", "prose": "Document"}[kind]
    origin = graph.node(label, "origin", key="origin")
    graph.task(kind, origin, text)
    return graph


def test_span_requires_whole_words_from_the_text():
    assert span("Sync Tool", "the new sync tool works") == "sync tool"
    assert span("sync", "resynced") == ""
    assert span("exact phrase", "exact phrase") == "", "an echoed prompt is not evidence"


def test_invented_text_is_rejected():
    graph = graph_with_job()
    assert apply_claim(graph, graph.jobs[0], {"feature": "deleted the database", "system": ""}) == 0
    assert len(graph.nodes) == 1


@pytest.mark.parametrize(
    ("text", "accepted"),
    [("Nora is assigned to Moderator", True), ("Nora might be assigned to Moderator", False)],
)
def test_hedged_sentences_never_become_facts(text: str, accepted: bool):
    graph = graph_with_job("prose", text)
    claim = {
        "entities": [],
        "relationships": [
            {
                "source": {"label": "Employee", "name": "Nora"},
                "predicate": "ASSIGNED",
                "target": {"label": "Responsibility", "name": "Moderator"},
                "quote": text,
            }
        ],
    }
    assert bool(apply_claim(graph, graph.jobs[0], claim)) is accepted


def test_text_with_masked_content_is_never_sent_to_the_model():
    graph = graph_with_job(text="Ask bob@example.com to change the list")
    assert graph.jobs == []


def test_one_bad_answer_does_not_stop_the_run_and_results_are_reused():
    graph = graph_with_job()
    graph.task("change", graph.jobs[0]["source"], "Second change to the audience list")
    calls = []

    def extract(job: dict) -> dict:
        calls.append(job["text"])
        if len(calls) == 1:
            raise ValueError("truncated JSON")
        return {"feature": "audience list", "system": ""}

    cache = MemoryCache()
    enrich(graph, {"TinyLlama": extract}, cache)
    assert graph.logs == {"LLM invalid output": 1, "LLM validated records": 1}
    assert len(calls) == 2

    enrich(graph, {"TinyLlama": extract}, cache)
    assert len(calls) == 2, "both results, including the rejected one, come from the cache"


def test_model_outage_stops_the_run_but_keeps_finished_work():
    graph = graph_with_job()
    graph.task("change", graph.jobs[0]["source"], "Second change to the audience list")
    cache = MemoryCache()
    answers = iter([{"feature": "audience list", "system": ""}])

    def extract(job: dict) -> dict:
        try:
            return next(answers)
        except StopIteration:
            raise RuntimeError("out of memory") from None

    with pytest.raises(RuntimeError, match="out of memory"):
        enrich(graph, {"TinyLlama": extract}, cache)
    assert len(cache) == 1


def test_the_second_model_is_asked_only_when_the_first_yields_nothing():
    graph = graph_with_job()
    graph.task("change", graph.jobs[0]["source"], "Second change to the audience list")
    asked = []

    def first(job: dict) -> dict:
        return {"feature": "audience list" if job["text"].startswith("Second") else "exact phrase", "system": ""}

    def second(job: dict) -> dict:
        asked.append(job["text"])
        return {"feature": "sync tool", "system": ""}

    enrich(graph, {"TinyLlama": first, "Qwen": second}, MemoryCache())
    assert asked == ["Moved the audience list to the new sync tool"]
    assert graph.logs == {"LLM validated records": 2}
    assert {n["name"] for n in graph.nodes.values() if n["kind"] == "Control"} == {"audience list", "sync tool"}
