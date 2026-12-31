"""Rebuild the golden files from the notebook's code (never from the new code).

RCC_NOTEBOOK=/path/RCC_Company_Graph.ipynb python -m tests.support.regenerate_golden
"""

import json
import os
from pathlib import Path

from tests.conftest import GOLDEN
from tests.support.notebook import build_with_notebook, load_notebook, plan_with_notebook
from tests.support.questions import QUESTIONS
from tests.support.workbooks import CANNED_CLAIMS, CUSTOMER_KEY, synthetic_workbooks
from tests.test_parity import fingerprint

notebook = load_notebook(Path(os.environ["RCC_NOTEBOOK"]))
graph = build_with_notebook(notebook, synthetic_workbooks(), CUSTOMER_KEY, CANNED_CLAIMS)
golden = {"version": notebook["graph_version"](graph), "collections": fingerprint(graph)}
(GOLDEN / "synthetic_graph.json").write_text(json.dumps(golden, indent=1) + "\n", encoding="utf-8")
plans = {question: plan_with_notebook(notebook, graph, question) for question in QUESTIONS}
(GOLDEN / "routing.json").write_text(json.dumps(plans, indent=1) + "\n", encoding="utf-8")
