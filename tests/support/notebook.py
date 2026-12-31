"""Run the original notebook's cells, unmodified, as the reference implementation."""

from __future__ import annotations

import hashlib
import json
import sys
import types
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

# Definitions only: no installs, database start-up, uploads or display cells.
DEFINITION_CELLS = [
    2,
    4,
    7,
    *range(9, 26),
    27,
    28,
    29,
    30,
    31,
    32,
    34,
    35,
    36,
    37,
    38,
    39,
    41,
    42,
    48,
    49,
    50,
    51,
    52,
    57,
]


def load_notebook(path: Path, cells: Sequence[int] = DEFINITION_CELLS) -> dict[str, Any]:
    notebook = json.loads(path.read_text(encoding="utf-8"))
    colab, files = types.ModuleType("google.colab"), types.ModuleType("google.colab.files")
    colab.files = files  # type: ignore[attr-defined]
    sys.modules["google.colab"], sys.modules["google.colab.files"] = colab, files
    namespace: dict[str, Any] = {"__name__": "notebook_reference"}
    for index in cells:
        source = "".join(notebook["cells"][index]["source"])
        exec(compile(source, f"<notebook cell {index}>", "exec", dont_inherit=True), namespace)
    return namespace


def build_with_notebook(ns: dict[str, Any], books: dict[int, Any], customer_key: str, claims: dict[str, Any]) -> Any:
    ns["CUSTOMER_SECRET"] = hashlib.sha256(customer_key.encode()).digest()

    class CannedChain:
        def invoke(self, job: dict[str, Any]) -> dict[str, Any]:
            return dict(claims[job["kind"]])

    ns["extract_chain"] = CannedChain()
    graph = ns["ingest_all"](lambda book: [tuple(tab) for tab in books[book]])
    ns["resolve_finance"](graph)
    ns["enrich"](graph)
    ns["validate_graph"](graph)
    return graph


def plan_with_notebook(ns: dict[str, Any], graph: Any, question: str) -> dict[str, Any]:
    ns["g"], ns["REFERENCE_DATE"] = graph, date(2026, 3, 31)
    plan = dict(ns["question_plan"]({"question": question})["plan"])
    route = plan.pop("route")
    return {"route": route, "args": plan.pop("args", plan)}
