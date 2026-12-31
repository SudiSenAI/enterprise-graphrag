"""The production code must build the same graph as the notebook.

Two levels of proof:
  * always: a golden graph that the notebook's own code produced from the synthetic workbooks;
  * with RCC_NOTEBOOK, RCC_SNAPSHOT and RCC_AUDIT_HTML set: run the notebook's cells side by
    side, and check the real snapshot and audit report. Those files are confidential and are
    not in the repository.
"""

from __future__ import annotations

import hashlib
import io
import json
from datetime import date

import pytest

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.core.text import hashid
from rcc_graph.extraction.claims import apply_claim
from rcc_graph.finance.audit import render_audit
from rcc_graph.ingest.pdfs import add_pdfs
from rcc_graph.storage.snapshots import dump_snapshot, graph_version, load_snapshot, validate_graph
from tests.conftest import GOLDEN, required_file
from tests.support.workbooks import CANNED_CLAIMS, CUSTOMER_KEY, PROSE_CLAIM, synthetic_workbooks

COLLECTIONS = ("nodes", "edges", "tabs", "measures", "resolved", "conflicts", "logs", "latest", "jobs")


def fingerprint(graph) -> dict:
    """Order matters: the first observation of an entity decides its name and source row."""
    digests = {}
    for name in COLLECTIONS:
        value = getattr(graph, name)
        items = [[k, v] for k, v in value.items()] if isinstance(value, dict) else value
        payload = json.dumps(items, ensure_ascii=False, sort_keys=True, default=str)
        digests[name] = {"count": len(value), "sha256": hashlib.sha256(payload.encode()).hexdigest()}
    return digests


def test_synthetic_graph_matches_the_notebook_golden(synthetic_graph):
    golden = json.loads((GOLDEN / "synthetic_graph.json").read_text(encoding="utf-8"))
    assert graph_version(synthetic_graph) == golden["version"]
    assert fingerprint(synthetic_graph) == golden["collections"]


def test_synthetic_graph_is_valid_and_survives_a_snapshot(synthetic_graph):
    validate_graph(synthetic_graph)
    restored = load_snapshot(dump_snapshot(synthetic_graph))
    for name in COLLECTIONS:
        if name != "jobs":  # queued text is checkpointed separately
            assert getattr(restored, name) == getattr(synthetic_graph, name), name
    assert graph_version(restored) == graph_version(synthetic_graph)


@pytest.fixture(scope="module")
def notebook():
    pytest.importorskip("torch")
    pytest.importorskip("IPython")
    from tests.support.notebook import load_notebook

    return load_notebook(required_file("RCC_NOTEBOOK"))


def test_side_by_side_with_the_notebook(notebook, synthetic_graph):
    from tests.support.notebook import build_with_notebook

    reference = build_with_notebook(notebook, synthetic_workbooks(), CUSTOMER_KEY, CANNED_CLAIMS)
    for name in COLLECTIONS:
        expected, actual = getattr(reference, name), getattr(synthetic_graph, name)
        assert actual == expected, name
        assert list(actual) == list(expected), f"{name} order"
    assert graph_version(synthetic_graph) == notebook["graph_version"](reference)


def test_pdfs_and_prose_claims_match_the_notebook(notebook):
    uploads = {
        "Team handbook.pdf": _pdf(["The Email team relies on Klaviyo.\nNora Vale is assigned to Moderator.", ""])
    }

    reference = notebook["new_graph"]()
    notebook["add_pdfs"](reference, uploads)
    graph = KnowledgeGraph()
    add_pdfs(graph, uploads)
    assert graph.nodes == reference.nodes
    assert graph.jobs == reference.jobs
    assert graph.logs == reference.logs == {"PDF pages needing OCR": 1}

    accepted = apply_claim(graph, graph.jobs[0], PROSE_CLAIM)
    assert accepted == notebook["apply_claim"](reference, reference.jobs[0], PROSE_CLAIM) > 0
    assert graph.nodes == reference.nodes
    assert graph.edges == reference.edges
    assert {"ASSIGNED", "MENTIONS"} <= {edge["rel"] for edge in graph.edges.values()}


def _pdf(pages: list[str]) -> bytes:
    canvas_module = pytest.importorskip("reportlab.pdfgen.canvas")
    buffer = io.BytesIO()
    canvas = canvas_module.Canvas(buffer, invariant=True)
    for page in pages:
        for number, line in enumerate(page.splitlines()):
            canvas.drawString(72, 720 - 20 * number, line)
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def test_real_snapshot_and_audit_report():
    """The supplied snapshot must reproduce the supplied audit, byte for byte."""
    graph = load_snapshot(required_file("RCC_SNAPSHOT").read_bytes())
    validate_graph(graph)
    published = required_file("RCC_AUDIT_HTML").read_bytes()
    assert render_audit(graph, date.fromisoformat(graph.snapshot_date)).encode() == published


def test_identifiers_are_stable():
    """Node IDs hash (domain, kind, key). This constant was computed by the notebook."""
    assert hashid("Company", "Webinar", "dit|2026-01-05|08:15") == "e47aab99ae24ffa8eb987f8d5aa96abd"
