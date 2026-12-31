from __future__ import annotations

import json
from datetime import date

import pytest

from rcc_graph.retrieval.revision import Revision
from rcc_graph.retrieval.router import plan_question
from tests.conftest import GOLDEN
from tests.support.questions import QUESTIONS

NOTEBOOK_PLANS = json.loads((GOLDEN / "routing.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def revision(synthetic_graph) -> Revision:
    return Revision("v1", date(2026, 3, 31), synthetic_graph)


@pytest.mark.parametrize("question", QUESTIONS)
def test_every_rule_routes_like_the_notebook(revision, question: str):
    plan, expected = plan_question(question, revision), NOTEBOOK_PLANS[question]
    assert plan.route == expected["route"]
    if plan.route != "note":  # notes were reworded where they named notebook functions
        assert plan.args == expected["args"]


@pytest.mark.parametrize("question", ["What is the total revenue for DIT?", "Revenue for DIT? And by month?"])
def test_a_question_mark_is_not_part_of_the_product(revision, question: str):
    """Regression: a stray "DIT?" product node used to capture these and return no revenue."""
    assert any(n["name"] == "DIT?" for n in revision.graph.nodes.values()), "the node itself must stay"
    plan = plan_question(question, revision)
    assert (plan.route, plan.args["product"]) == ("calc", "DIT")


def test_longer_product_names_win(revision):
    assert plan_question("Revenue for DIT UNL in January", revision).args["product"] == "DIT UNL"


@pytest.mark.parametrize(
    ("question", "hint"),
    [
        ("What was the net revenue for DIT?", "separate source mapping"),
        ("Revenue for ZZZQ", "Unrecognized product"),
        ("Revenue for DIT in 2027", "later than"),
        ("Revenue for DIT in 2025 and 2026", "single calendar year"),
        ("Revenue for DIT on 2026-02-31", "not a calendar date"),
    ],
)
def test_unsupported_financial_questions_say_so_instead_of_guessing(revision, question: str, hint: str):
    plan = plan_question(question, revision)
    assert plan.route == "note"
    assert hint in plan.args["note"]


def test_two_names_become_a_path_search_and_free_text_becomes_discovery(revision):
    assert plan_question("Kira Stone and DIT", revision).route == "between"
    assert plan_question("cart abandonment", revision).route == "search"


def test_paths_between_entities_stay_within_the_hop_limit(revision):
    rows = revision.paths_between("Kira Stone", "DIT")
    assert rows
    assert all(1 <= len(row["rels"]) <= 4 for row in rows)
    assert all(len(row["ids"]) == len(row["rels"]) + 1 for row in rows)
    assert revision.paths_between("Kira Stone", "Nobody") == []
    assert revision.paths_between("Kira Stone", "DIT", hops=1) == [r for r in rows if len(r["rels"]) == 1]
