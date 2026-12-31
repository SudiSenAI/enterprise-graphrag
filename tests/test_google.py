"""Google client behaviour against a scripted HTTP session: quotas, outages, and the per-tab fallback."""

from __future__ import annotations

import io
import json
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
import requests
from openpyxl import Workbook

from rcc_graph.ingest.catalog import load_catalog
from rcc_graph.ingest.google import GoogleError, GoogleSource, default_policy, is_transient, prefetched
from rcc_graph.resilience import RetryPolicy

NATIVE = {"mimeType": "application/vnd.google-apps.spreadsheet"}
TABS = {
    "sheets": [
        {"properties": {"title": "Second", "sheetId": 7, "index": 1, "hidden": True}},
        {"properties": {"title": "First", "sheetId": 5, "index": 0}},
    ]
}


def reply(status: int, body: Any = None, headers: dict[str, str] | None = None) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = body if isinstance(body, bytes) else json.dumps(body or {}).encode()
    response.headers.update(headers or {})
    return response


class ScriptedSession:
    def __init__(self, answer: Callable[[str], Any]) -> None:
        self.answer, self.urls = answer, []

    def get(self, url: str, **_: Any) -> requests.Response:
        self.urls.append(url)
        result = self.answer(url)
        if isinstance(result, Exception):
            raise result
        return result


def source(session: ScriptedSession, waits: list[float]) -> GoogleSource:
    base = default_policy()
    policy = RetryPolicy(
        "google", is_transient, attempts=base.attempts, base=base.base, cap=base.cap, sleep=waits.append
    )
    return GoogleSource(load_catalog(), lambda: session, policy)


def xlsx(*titles: str) -> bytes:
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title in titles:
        workbook.create_sheet(title).append(["Product", "DIT", "#N/A"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_transient_failures_are_retried_and_quota_errors_wait_for_the_window():
    script = [
        requests.ConnectionError(),
        reply(503),
        reply(429),
        reply(403, {"error": {"errors": [{"reason": "userRateLimitExceeded"}]}}),
        reply(429, headers={"Retry-After": "7"}),
    ]
    waits: list[float] = []
    found = source(
        ScriptedSession(lambda url: script.pop(0) if script else reply(200, {"version": "9"})), waits
    ).versions()
    assert found["1"] == ("9", None)
    assert len(found) == 17
    assert len(waits) == 5
    assert waits[0] <= 1
    assert waits[2] >= 60, "429 without Retry-After waits for the per-minute quota to refill"
    assert waits[3] >= 60, "Drive reports quota errors as 403"
    assert 7 <= waits[4] < 60


@pytest.mark.parametrize("status", [401, 403, 404])
def test_permission_errors_fail_at_once(status: int):
    waits: list[float] = []
    session = ScriptedSession(lambda url: reply(status))
    with pytest.raises(GoogleError, match=str(status)):
        source(session, waits).fetch(1)
    assert waits == []
    assert len(session.urls) == 1


def test_native_sheet_is_exported_with_live_titles_and_visibility():
    def answer(url: str) -> requests.Response:
        if url.endswith("/export"):
            return reply(200, xlsx("First", "Second"))
        return reply(200, TABS if "sheets.googleapis" in url else NATIVE)

    first, second = source(ScriptedSession(answer), []).fetch(1)
    assert (first.title, first.visibility, second.title, second.visibility) == ("First", "visible", "Second", "hidden")
    assert first.url.endswith("#gid=5")
    assert first.rows == [(1, {1: "Product", 2: "DIT"})]  # error cells are dropped


@pytest.mark.parametrize(
    "export", [reply(403, {"error": {"errors": [{"reason": "exportSizeLimitExceeded"}]}}), reply(200, xlsx("First"))]
)
def test_oversized_or_mismatched_export_falls_back_to_tab_reads(export: requests.Response):
    def answer(url: str) -> requests.Response:
        if url.endswith("/export"):
            return export
        if "/values/" in url:
            return reply(200, {"values": [[], ["Product", "", "DIT"]]})
        return reply(200, TABS if "sheets.googleapis" in url else NATIVE)

    tabs = source(ScriptedSession(answer), []).fetch(1)
    assert [tab.title for tab in tabs] == ["First", "Second"]
    assert tabs[0].rows == [(2, {1: "Product", 3: "DIT"})]


def test_uploaded_excel_files_are_downloaded_directly():
    def answer(url: str) -> requests.Response:
        return (
            reply(200, {"mimeType": "application/vnd.ms-excel"}) if len(session.urls) == 1 else reply(200, xlsx("Only"))
        )

    session = ScriptedSession(answer)
    assert [tab.title for tab in source(session, []).fetch(3)] == ["Only"]


def test_prefetch_keeps_order_and_bounds_parallel_downloads():
    active, peak, lock = 0, 0, threading.Lock()

    def fetch(number: int) -> list:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.01)
        with lock:
            active -= 1
        return [number]

    order = [5, 4, 1, 2, 3, 6, 7]
    with prefetched(fetch, order, workers=3) as take:
        assert [take(number) for number in order] == [[n] for n in order]
    assert 1 < peak <= 3


def test_prefetch_reports_a_failure_for_the_right_workbook_and_continues():
    def fetch(number: int) -> list:
        if number == 2:
            raise ConnectionError("two")
        return [number]

    with prefetched(fetch, [1, 2, 3], workers=2) as take:
        assert take(1) == [1]
        with pytest.raises(ConnectionError, match="two"):
            take(2)
        assert take(3) == [3]
