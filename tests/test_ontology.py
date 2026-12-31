"""The graph schema is a contract: labels, relations, and their endpoints must not drift."""

import json

from rcc_graph.core.ontology import CORE_LABELS, KINDS, RULES
from rcc_graph.retrieval.patterns import PATTERNS
from tests.conftest import GOLDEN

GOLDEN_SCHEMA = json.loads((GOLDEN / "ontology.json").read_text(encoding="utf-8"))


def test_labels_are_the_notebook_labels():
    assert sorted(KINDS) == GOLDEN_SCHEMA["labels"]
    assert len(KINDS) == 54


def test_relations_and_endpoints_are_the_notebook_relations():
    actual = {relation: sorted(list(pair) for pair in pairs) for relation, pairs in RULES.items()}
    assert actual == GOLDEN_SCHEMA["relations"]
    assert len(actual) == 59
    assert sum(map(len, actual.values())) == 219


def test_embedded_labels_and_query_patterns_are_unchanged():
    assert sorted(CORE_LABELS) == GOLDEN_SCHEMA["embedded_labels"]
    assert GOLDEN_SCHEMA["patterns"] == PATTERNS
