"""LangGraph workflow: route a question, run exactly one operation, return structured evidence."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from rcc_graph.core.text import norm
from rcc_graph.embedding import QueryEncoder
from rcc_graph.finance.calculator import Calculation, calculate
from rcc_graph.graphdb.client import GraphClient
from rcc_graph.graphdb.vectors import similar
from rcc_graph.resilience import Unavailable
from rcc_graph.retrieval.patterns import neighbours, trace
from rcc_graph.retrieval.revision import Revision
from rcc_graph.retrieval.router import Plan, plan_question

log = logging.getLogger(__name__)
_STOPWORDS = set("who what are when how from for the and which did any our how with was".split())


class AskState(TypedDict, total=False):
    question: str
    limit: int
    revision: Revision  # pinned for the whole request, even if a new one goes live meanwhile
    plan: Plan
    output: dict[str, Any]


class QuestionWorkflow:
    def __init__(self, db: GraphClient, encoder: QueryEncoder, graph_ready: Callable[[Revision], None]) -> None:
        self._db = db
        self._encoder = encoder
        self._graph_ready = graph_ready
        flow: Any = StateGraph(AskState)
        flow.add_node("route", self._route)
        flow.add_edge(START, "route")
        operations = {
            "path": self._path,
            "between": self._between,
            "calc": self._calc,
            "search": self._search,
            "note": self._note,
        }
        for name, operation in operations.items():
            flow.add_node(name, operation)
            flow.add_edge(name, END)
        flow.add_conditional_edges("route", lambda state: state["plan"].route, {name: name for name in operations})
        self._app = flow.compile()

    def ask(self, question: str, revision: Revision, limit: int) -> tuple[Plan, dict[str, Any]]:
        state = self._app.invoke({"question": question, "limit": limit, "revision": revision})
        return state["plan"], state["output"]

    @staticmethod
    def _route(state: AskState) -> AskState:
        return {"plan": plan_question(state["question"], state["revision"])}

    def _path(self, state: AskState) -> AskState:
        self._graph_ready(state["revision"])
        paths = trace(self._db, state["revision"].version, limit=state["limit"], **state["plan"].args)
        return {"output": {"pattern": state["plan"].args["pattern"], "paths": paths}}

    @staticmethod
    def _between(state: AskState) -> AskState:
        args = state["plan"].args
        paths = state["revision"].paths_between(args["left"], args["right"], args["domain"], limit=state["limit"])
        return {"output": {"pattern": "between", "paths": paths}}

    @staticmethod
    def _calc(state: AskState) -> AskState:
        request = Calculation.model_validate(state["plan"].args)
        return {"output": calculate(state["revision"].graph, request)}

    @staticmethod
    def _note(state: AskState) -> AskState:
        return {"output": dict(state["plan"].args)}

    def _search(self, state: AskState) -> AskState:
        """Vector and keyword leads. Keyword search still works when Neo4j or the embedder is down."""
        question, revision, limit = state["question"], state["revision"], state["limit"]
        domain = state["plan"].args["domain"]
        terms = set(re.findall(r"[a-z0-9]{3,}", norm(question))) - _STOPWORDS
        output: dict[str, Any] = {
            "search": [],
            "blocks": [{"ref": p.ref, "text": p.text} for p in revision.matching_rows(terms, domain, limit)],
            "paths": [],
            "degraded": [],
        }
        try:
            self._graph_ready(revision)
            hits = similar(self._db, revision.version, self._encoder.embed_query(question), domain, limit)
            entities = [hit["id"] for hit in hits if hit["kind"] not in ("SourceBlock", "Worksheet")]
            output["search"] = hits
            output["paths"] = neighbours(self._db, revision.version, entities, limit)
        except Unavailable as error:
            log.warning("search degraded", extra={"dependency": error.dependency})
            output["degraded"].append(error.dependency)
        return {"output": output}
