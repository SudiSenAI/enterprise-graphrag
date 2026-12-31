"""Read the source workbooks from Google Drive and Sheets with a read-only service account."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any
from urllib.parse import quote

import requests
from google.auth.exceptions import TransportError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials

from rcc_graph.ingest.catalog import Book, Catalog
from rcc_graph.ingest.context import SheetTab
from rcc_graph.ingest.workbook import as_rows, read_xlsx, tab_url, visibility
from rcc_graph.resilience import RetryPolicy

log = logging.getLogger(__name__)

SCOPES = (
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
)
_DRIVE = "https://www.googleapis.com/drive/v3/files/{}"
_SHEETS = "https://sheets.googleapis.com/v4/spreadsheets/{}"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_NATIVE = "application/vnd.google-apps.spreadsheet"
_TIMEOUT = (10, 150)
_QUOTA_WINDOW = 60.0  # Google read quotas refill per minute
_QUOTA_REASONS = {"rateLimitExceeded", "userRateLimitExceeded"}

SourceVersion = tuple[str | None, str | None]


class GoogleError(RuntimeError):
    def __init__(self, status: int, reason: str, retry_after: float | None = None) -> None:
        super().__init__(f"Google API returned {status} ({reason})")
        self.status = status
        self.reason = reason
        self.retry_after = retry_after

    @property
    def transient(self) -> bool:
        return self.status in (408, 429, 500, 502, 503, 504) or self.reason in _QUOTA_REASONS


class SourcesChanged(RuntimeError):
    """A workbook was edited while it was being read; the build must start again."""


def is_transient(error: BaseException) -> bool:
    if isinstance(error, GoogleError):
        return error.transient
    return isinstance(
        error, (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError, TransportError)
    )


def default_policy() -> RetryPolicy:
    return RetryPolicy("google", is_transient, attempts=7, base=1.0, cap=60.0, deadline=600.0)


class GoogleSource:
    def __init__(
        self, catalog: Catalog, new_session: Callable[[], requests.Session], policy: RetryPolicy | None = None
    ) -> None:
        self._catalog = catalog
        self._new_session = new_session
        self._policy = policy or default_policy()
        self._local = threading.local()

    @classmethod
    def from_service_account(cls, catalog: Catalog, credentials_json: str) -> GoogleSource:
        try:
            info = json.loads(credentials_json)
        except json.JSONDecodeError:
            raise ValueError("RCC_GOOGLE_SERVICE_ACCOUNT_JSON is not valid JSON") from None
        credentials = Credentials.from_service_account_info(info, scopes=SCOPES)
        return cls(catalog, lambda: AuthorizedSession(credentials))

    def versions(self) -> dict[str, SourceVersion]:
        """Drive revision of every workbook. Formula-only recalculation does not change it."""
        found: dict[str, SourceVersion] = {}
        for number, book in sorted(self._catalog.books.items()):
            info = self._get(
                _DRIVE.format(book.spreadsheet_id), {"supportsAllDrives": "true", "fields": "version,modifiedTime"}
            ).json()
            found[str(number)] = (info.get("version"), info.get("modifiedTime"))
        return found

    def fetch(self, number: int) -> list[SheetTab]:
        book = self._catalog.books[number]
        drive, sheets = _DRIVE.format(book.spreadsheet_id), _SHEETS.format(book.spreadsheet_id)
        info = self._get(drive, {"fields": "id,name,mimeType", "supportsAllDrives": "true"}).json()
        if info["mimeType"] != _NATIVE:
            return list(read_xlsx(self._get(drive, {"alt": "media", "supportsAllDrives": "true"}).content, book))

        listing = self._get(sheets, {"fields": "sheets(properties(title,sheetId,hidden,index,sheetType))"}).json()
        live = sorted((s["properties"] for s in listing["sheets"]), key=lambda tab: tab.get("index", 0))
        try:
            return list(read_xlsx(self._get(drive + "/export", {"mimeType": _XLSX}).content, book, live))
        except Exception as error:
            # Drive refuses exports above its size limit, and an edited workbook can disagree
            # with the tab list. Reading tab by tab covers both.
            log.warning("export unusable, reading tabs", extra={"book": number, "error": type(error).__name__})
        return [self._read_tab(book, sheets, tab) for tab in live]

    def _read_tab(self, book: Book, sheets: str, tab: dict[str, Any]) -> SheetTab:
        escaped = tab["title"].replace("'", "''")
        payload = self._get(
            f"{sheets}/values/" + quote(f"'{escaped}'", safe=""),
            {"valueRenderOption": "FORMATTED_VALUE", "majorDimension": "ROWS"},
        ).json()
        rows = as_rows(payload.get("values", []))
        return SheetTab(tab["title"], visibility(tab), rows, tab_url(book, tab.get("sheetId", 0)))

    def _get(self, url: str, params: dict[str, str]) -> requests.Response:
        def attempt() -> requests.Response:
            response = self._session().get(url, params=params, timeout=_TIMEOUT, headers={"Cache-Control": "no-cache"})
            if response.status_code >= 400:
                raise _error_from(response)
            return response

        return self._policy.call(attempt)

    def _session(self) -> requests.Session:
        # requests sessions are not safe to share between the prefetch threads.
        if not hasattr(self._local, "session"):
            self._local.session = self._new_session()
        session: requests.Session = self._local.session
        return session


def _error_from(response: requests.Response) -> GoogleError:
    try:
        reason = str(response.json()["error"]["errors"][0]["reason"])
    except (ValueError, KeyError, IndexError, TypeError):
        reason = response.reason or "unknown"
    header = response.headers.get("Retry-After", "")
    retry_after = float(header) if header.isdigit() else None
    if retry_after is None and (response.status_code == 429 or reason in _QUOTA_REASONS):
        retry_after = _QUOTA_WINDOW
    return GoogleError(response.status_code, reason, retry_after)


@contextmanager
def prefetched(
    fetch: Callable[[int], list[SheetTab]], order: Sequence[int], workers: int
) -> Iterator[Callable[[int], list[SheetTab]]]:
    """Download workbooks in parallel while the caller still consumes them in order.

    At most ``workers`` downloads run or wait unread, which bounds memory.
    """
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="fetch")
    upcoming = iter(order)
    pending: dict[int, Future[list[SheetTab]]] = {}

    def top_up() -> None:
        while len(pending) < workers and (number := next(upcoming, None)) is not None:
            pending[number] = pool.submit(fetch, number)

    def take(number: int) -> list[SheetTab]:
        top_up()
        try:
            return pending.pop(number).result()
        finally:
            top_up()

    try:
        yield take
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
