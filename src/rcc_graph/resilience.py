"""Retry with exponential backoff and full jitter, plus a circuit breaker.

One layer owns retries for each dependency. Library-level retries are turned off
where this module is used, so attempts never multiply.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from tenacity import RetryCallState, Retrying, retry_if_exception, stop_after_attempt, stop_before_delay
from tenacity.wait import wait_random_exponential

log = logging.getLogger(__name__)
T = TypeVar("T")


class Unavailable(RuntimeError):
    """A dependency is down or shedding load; the caller may try again later."""

    def __init__(self, dependency: str, retry_after: float = 5.0) -> None:
        super().__init__(f"{dependency} is unavailable")
        self.dependency = dependency
        self.retry_after = retry_after


@dataclass(frozen=True)
class RetryPolicy:
    """Waits are drawn from uniform(0, min(cap, base * 2 ** (attempt - 1))).

    A server-provided wait (``retry_after`` on the exception) is a floor under that draw.
    ``deadline`` bounds the total time, including the wait that would come next.
    """

    name: str
    retry_on: Callable[[BaseException], bool]
    attempts: int = 5
    base: float = 0.5
    cap: float = 30.0
    deadline: float = 120.0
    sleep: Callable[[float], None] = time.sleep

    def call(self, operation: Callable[[], T]) -> T:
        jitter = wait_random_exponential(multiplier=self.base, max=self.cap)

        def wait(state: RetryCallState) -> float:
            error = state.outcome.exception() if state.outcome else None
            floor = getattr(error, "retry_after", None) or 0.0
            return float(floor) + jitter(state)

        def report(state: RetryCallState) -> None:
            error = state.outcome.exception() if state.outcome else None
            log.warning(
                "retrying",
                extra={
                    "dependency": self.name,
                    "attempt": state.attempt_number,
                    "wait_s": round(state.next_action.sleep, 2) if state.next_action else None,
                    "error": type(error).__name__,
                },
            )

        retrying = Retrying(
            stop=stop_after_attempt(self.attempts) | stop_before_delay(self.deadline),
            wait=wait,
            retry=retry_if_exception(self.retry_on),
            before_sleep=report,
            sleep=self.sleep,
            reraise=True,
        )
        return retrying(operation)


class CircuitBreaker:
    """Fail fast after repeated failures, then let one probe through after ``reset_after`` seconds."""

    def __init__(
        self,
        name: str,
        *,
        failures: int = 5,
        reset_after: float = 15.0,
        trips_on: Callable[[BaseException], bool] = lambda error: True,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.name = name
        self._limit = failures
        self._reset_after = reset_after
        self._trips_on = trips_on
        self._clock = clock
        self._lock = threading.Lock()
        self._consecutive = 0
        self._opened_at: float | None = None
        self._probing = False

    @property
    def state(self) -> str:
        with self._lock:
            if self._opened_at is None:
                return "closed"
            return "half-open" if self._clock() - self._opened_at >= self._reset_after else "open"

    def call(self, operation: Callable[[], T]) -> T:
        self._admit()
        try:
            result = operation()
        except BaseException as error:
            self._record_failure(error)
            raise
        self._record_success()
        return result

    def _admit(self) -> None:
        with self._lock:
            if self._opened_at is None:
                return
            remaining = self._reset_after - (self._clock() - self._opened_at)
            if remaining > 0 or self._probing:
                raise Unavailable(self.name, retry_after=max(1.0, remaining))
            self._probing = True

    def _record_success(self) -> None:
        with self._lock:
            if self._opened_at is not None:
                log.info("circuit closed", extra={"dependency": self.name})
            self._consecutive, self._opened_at, self._probing = 0, None, False

    def _record_failure(self, error: BaseException) -> None:
        with self._lock:
            was_probe, self._probing = self._probing, False
            if not self._trips_on(error):
                # The dependency answered (for example with a syntax error), so it is healthy.
                self._consecutive, self._opened_at = 0, None
                return
            self._consecutive += 1
            if was_probe or self._consecutive >= self._limit:
                if self._opened_at is None:
                    log.error("circuit opened", extra={"dependency": self.name})
                self._opened_at = self._clock()


class Bulkhead:
    """Cap concurrent use of a dependency; excess callers are rejected instead of queueing forever."""

    def __init__(self, name: str, limit: int, max_wait: float) -> None:
        self.name = name
        self._slots = threading.BoundedSemaphore(limit)
        self._max_wait = max_wait

    def call(self, operation: Callable[[], T]) -> T:
        if not self._slots.acquire(timeout=self._max_wait):
            raise Unavailable(self.name, retry_after=2.0)
        try:
            return operation()
        finally:
            self._slots.release()
