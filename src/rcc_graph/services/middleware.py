"""Request IDs, access logs, safe headers, load shedding and uniform dependency errors."""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from rcc_graph.observability import correlation_id
from rcc_graph.resilience import Unavailable

log = logging.getLogger("rcc_graph.access")
_PROBES = {"/healthz", "/readyz"}
_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{8,64}")


def install(app: FastAPI, max_concurrent: int) -> None:
    in_flight = 0

    @app.exception_handler(Unavailable)
    def unavailable(_: Request, error: Unavailable) -> JSONResponse:
        return JSONResponse(
            {"detail": str(error), "dependency": error.dependency},
            status_code=503,
            headers={"Retry-After": str(max(1, round(error.retry_after)))},
        )

    @app.middleware("http")
    async def handle(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        nonlocal in_flight
        if request.url.path in _PROBES:
            return await call_next(request)
        supplied = request.headers.get("X-Request-ID", "")
        request_id = supplied if _REQUEST_ID.fullmatch(supplied) else uuid.uuid4().hex
        token = correlation_id.set(request_id)
        started = time.perf_counter()
        response: Response
        try:
            if in_flight >= max_concurrent:
                response = JSONResponse({"detail": "Server is busy"}, status_code=503, headers={"Retry-After": "2"})
            else:
                in_flight += 1
                try:
                    response = await call_next(request)
                except Exception:
                    log.exception("unhandled error", extra={"path": request.url.path})
                    response = JSONResponse({"detail": "Internal error", "request_id": request_id}, status_code=500)
                finally:
                    in_flight -= 1
            response.headers["X-Request-ID"] = request_id
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            # Paths only: questions can name people and are never logged.
            log.info(
                "request",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "ms": round((time.perf_counter() - started) * 1000),
                },
            )
            return response
        finally:
            correlation_id.reset(token)
