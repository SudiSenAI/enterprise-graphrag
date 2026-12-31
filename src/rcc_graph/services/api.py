"""Query API. Serves one published graph revision at a time and never writes to the graph."""

from __future__ import annotations

import json
import logging
import uuid
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from rcc_graph.config import Settings, get_settings
from rcc_graph.core.ontology import KINDS, RULES
from rcc_graph.core.text import money
from rcc_graph.embedding import QueryEncoder
from rcc_graph.embedding.remote import RemoteEncoder
from rcc_graph.finance.audit import render_audit
from rcc_graph.finance.calculator import Calculation, calculate
from rcc_graph.graphdb.client import GraphClient
from rcc_graph.ingest.catalog import load_catalog
from rcc_graph.observability import configure_logging
from rcc_graph.retrieval.patterns import MAX_PATHS, PATTERNS, trace
from rcc_graph.retrieval.view import ResultView
from rcc_graph.retrieval.workflow import QuestionWorkflow
from rcc_graph.services import middleware
from rcc_graph.services.auth import authenticator
from rcc_graph.services.live_revision import LiveRevision
from rcc_graph.storage.objects import open_store
from rcc_graph.storage.revisions import RevisionStore

log = logging.getLogger(__name__)
Domain = Literal["Company", "Aurora"]
_DISCOVERY = "Source discovery only. Related entries are leads, not verified answers."


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AskRequest(_Request):
    question: str = Field(min_length=2, max_length=1000)
    limit: int = Field(default=8, ge=1, le=60)
    include_sessions: bool = Field(default=False, description="Return every session behind a calculation")


class TraceRequest(_Request):
    pattern: str
    product: str = Field(default="", max_length=65)
    person: str = Field(default="", max_length=65)
    contains: str = Field(default="", max_length=120)
    domain: Domain = "Company"
    start: date | None = None
    end: date | None = None
    limit: int = Field(default=12, ge=1, le=MAX_PATHS)


class BetweenRequest(_Request):
    left: str = Field(min_length=1, max_length=250)
    right: str = Field(min_length=1, max_length=250)
    domain: Domain = "Company"
    hops: int = Field(default=4, ge=1, le=4)
    limit: int = Field(default=6, ge=1, le=50)


class CalculateRequest(_Request):
    metric: Literal["monthly_revenue", "ytd_revenue", "ytd_return"] = "monthly_revenue"
    product: str = Field(default="DIT", min_length=1, max_length=65)
    as_of: date | None = Field(default=None, description="Defaults to the data cut of the live revision")
    start_month: int = Field(default=1, ge=1, le=12)
    end_month: int | None = Field(default=None, ge=1, le=12)
    include_sessions: bool = False


def create_app(
    settings: Settings | None = None,
    db: GraphClient | None = None,
    encoder: QueryEncoder | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    db = db or GraphClient(settings.neo4j, interactive=True)
    encoder = encoder or RemoteEncoder(settings.embedder_url)
    live = LiveRevision(RevisionStore(open_store(settings.object_store)), db, settings.revision_poll_s)
    workflow = QuestionWorkflow(db, encoder, live.require_in_neo4j)
    view = ResultView(load_catalog())
    reader = Depends(authenticator(settings))
    admin = Depends(authenticator(settings, admin=True))

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        live.start()
        yield
        live.stop()
        db.close()

    app = FastAPI(title="RCC company graph", version="1.0.0", lifespan=lifespan)
    middleware.install(app, settings.max_concurrent_requests)

    def envelope(**body: Any) -> dict[str, Any]:
        revision = live.current()
        return {"revision": revision.version, "data_cut": str(revision.reference_date), **body}

    # --- health ---

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "alive"}

    @app.get("/readyz", include_in_schema=False)
    def readyz(response: Response) -> dict[str, Any]:
        """Ready once a revision is loaded. A Neo4j outage degrades answers but must not
        take every task out of the load balancer: calculations still work."""
        if not live.loaded:
            response.status_code = 503
        return {"loaded": live.loaded, "neo4j": db.breaker.state, "refreshed_s_ago": live.seconds_since_refresh}

    # --- questions ---

    @app.post("/v1/ask", dependencies=[reader])
    def ask(request: AskRequest) -> dict[str, Any]:
        revision = live.current()
        plan, output = workflow.ask(request.question, revision, request.limit)
        body: dict[str, Any] = {"route": plan.route, "plan": plan.args}
        if plan.route == "note":
            return envelope(**body, answer=output["note"])
        if plan.route == "calc":
            return envelope(**body, answer=_calc_answer(output), result=_calc_body(output, request.include_sessions))
        paths = [view.path(revision, row) for row in output["paths"]]
        if plan.route == "search":
            rows = [{**view.evidence(revision, b["ref"]), "text": b["text"]} for b in output["blocks"]]
            result = {
                "matches": output["search"],
                "source_rows": rows,
                "paths": paths,
                "degraded": output["degraded"],
            }
            return envelope(**body, answer=_DISCOVERY, result=result)
        answer = "; ".join(p["text"] for p in paths) or "No matching verified path. Check names, dates or domain."
        # Paths are an ordered sample; "truncated" says that more may exist.
        result = {"pattern": output["pattern"], "paths": paths, "truncated": len(paths) >= request.limit}
        return envelope(**body, answer=answer, result=result)

    @app.post("/v1/trace", dependencies=[reader])
    def run_trace(request: TraceRequest) -> dict[str, Any]:
        """Run one named multi-hop pattern with explicit filters."""
        if request.pattern not in PATTERNS:
            raise HTTPException(422, f"Unknown pattern. Choose one of {', '.join(sorted(PATTERNS))}")
        revision = live.current()
        live.require_in_neo4j(revision)
        rows = trace(
            db,
            revision.version,
            request.pattern,
            product=request.product,
            person=request.person,
            contains=request.contains,
            domain=request.domain,
            start=str(request.start or ""),
            end=str(request.end or ""),
            limit=request.limit,
        )
        return envelope(pattern=request.pattern, paths=[view.path(revision, row) for row in rows])

    @app.post("/v1/paths", dependencies=[reader])
    def paths_between(request: BetweenRequest) -> dict[str, Any]:
        """Shortest business paths between two exact entity names."""
        revision = live.current()
        rows = revision.paths_between(request.left, request.right, request.domain, request.hops, request.limit)
        return envelope(paths=[view.path(revision, row) for row in rows])

    @app.post("/v1/calculate", dependencies=[reader])
    def run_calculation(request: CalculateRequest) -> dict[str, Any]:
        revision = live.current()
        arguments = request.model_dump(exclude={"include_sessions"})
        arguments["as_of"] = request.as_of or revision.reference_date
        try:
            calculation = Calculation(**arguments)
        except ValidationError as error:
            raise HTTPException(422, "; ".join(issue["msg"] for issue in error.errors())) from None
        output = calculate(revision.graph, calculation)
        return envelope(answer=_calc_answer(output), result=_calc_body(output, request.include_sessions))

    # --- reference ---

    @app.get("/v1/audit", dependencies=[reader], response_class=HTMLResponse)
    def audit(as_of: Annotated[date | None, Query()] = None) -> HTMLResponse:
        revision = live.current()
        return HTMLResponse(
            render_audit(revision.graph, as_of or revision.reference_date),
            headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"},
        )

    @app.get("/v1/schema", dependencies=[reader])
    def schema() -> dict[str, Any]:
        relations = {name: sorted(f"{a}->{b}" for a, b in pairs) for name, pairs in sorted(RULES.items())}
        return {"labels": sorted(KINDS), "relations": relations, "patterns": PATTERNS}

    @app.get("/v1/sources", dependencies=[reader])
    def sources() -> dict[str, Any]:
        """Coverage and freshness of the inputs behind the live revision."""
        graph = live.current().graph
        return envelope(
            latest=graph.latest,
            checks=dict(graph.logs),
            review=dict(Counter(c["reason"] for c in graph.conflicts)),
            extraction_models=graph.extraction_models,
            tabs=list(graph.tabs.values()),
        )

    @app.get("/v1/sources/{ref}", dependencies=[reader])
    def locate(ref: Annotated[str, Path(max_length=60)]) -> dict[str, str]:
        """Resolve an evidence locator such as B01.T003.R1026 to its sheet and cell."""
        found = view.evidence(live.current(), ref)
        if "url" not in found:
            raise HTTPException(404, "No such source row")
        return found

    # --- operations ---

    @app.post("/v1/admin/refresh", dependencies=[admin], status_code=202)
    def refresh(force: bool = False) -> dict[str, str]:
        """Start a pipeline run now instead of waiting for the schedule."""
        if not settings.pipeline_state_machine_arn:
            raise HTTPException(501, "No pipeline is configured. Locally, run: docker compose run --rm pipeline run")
        import boto3

        execution = boto3.client("stepfunctions").start_execution(
            stateMachineArn=settings.pipeline_state_machine_arn,
            name=f"api-{uuid.uuid4().hex}",
            input=json.dumps({"force": force, "snapshot_key": ""}),
        )
        return {"execution_arn": execution["executionArn"]}

    return app


def _calc_body(output: dict[str, Any], include_sessions: bool) -> dict[str, Any]:
    body = dict(output)
    sessions = body.pop("sessions")
    body["session_count"] = len(sessions)
    if include_sessions:
        body["sessions"] = sessions
    return body


def _calc_answer(output: dict[str, Any]) -> str:
    total, months = output["total"], list(output["months"])
    period = months[0] if len(months) == 1 else f"{months[0]} to {months[-1]}"
    if total["combined_cents"] is None:
        return f"No mapped webinar gross for {output['product']}, {period}."
    parts = [f"{output['product']} webinar gross, {period}: {money(total['reported_cents'])} reported"]
    if total["provisional_cents"] is not None:
        parts.append(f"{money(total['provisional_cents'])} provisional")
        parts.append(f"{money(total['combined_cents'])} combined")
    answer = ", ".join(parts) + f" (as of {output['as_of']})."
    returns = output.get("returns")
    if returns:
        answer += f" YTD ROI {returns['roi_ytd'] or 'unavailable'}"
        if returns.get("matched_roi") and not returns["roi_ytd"]:
            answer += (
                f"; {returns['matched_roi']} on the {returns['matched_days']} of {returns['expected_days']} dates "
                "that have both inputs"
            )
        answer += f". Year-over-year gross growth {returns['gross_growth_ytd'] or 'unavailable'}."
    return answer
