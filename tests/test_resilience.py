from __future__ import annotations

import threading

import pytest

from rcc_graph.resilience import Bulkhead, CircuitBreaker, RetryPolicy, Unavailable


class Flaky:
    def __init__(self, failures: int, error: Exception | None = None) -> None:
        self.failures, self.calls = failures, 0
        self.error = error or ConnectionError("down")

    def __call__(self) -> str:
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error
        return "ok"


def policy(waits: list[float], **overrides) -> RetryPolicy:
    options = {"attempts": 6, "base": 1.0, "cap": 8.0, "deadline": 1000.0} | overrides
    return RetryPolicy("test", lambda e: isinstance(e, ConnectionError), sleep=waits.append, **options)


def test_waits_grow_exponentially_with_jitter_and_respect_the_cap():
    ceilings = [1, 2, 4, 8, 8]
    samples = []
    for _ in range(200):
        waits: list[float] = []
        assert policy(waits).call(Flaky(5)) == "ok"
        assert len(waits) == 5
        assert all(0 <= wait <= ceiling for wait, ceiling in zip(waits, ceilings, strict=True))
        samples.append(waits)
    # Full jitter: clients that fail together must not retry together.
    assert len({round(waits[2], 3) for waits in samples}) > 100
    means = [sum(column) / len(column) for column in zip(*samples, strict=True)]
    assert means[0] < means[1] < means[2] < means[3]


def test_gives_up_after_the_last_attempt_with_the_original_error():
    operation = Flaky(99)
    with pytest.raises(ConnectionError):
        policy([], attempts=3).call(operation)
    assert operation.calls == 3


def test_permanent_errors_are_not_retried():
    operation = Flaky(99, ValueError("bad request"))
    with pytest.raises(ValueError, match="bad request"):
        policy([]).call(operation)
    assert operation.calls == 1


def test_server_requested_wait_is_a_floor():
    error = ConnectionError()
    error.retry_after = 60.0
    waits: list[float] = []
    policy(waits).call(Flaky(1, error))
    assert 60 <= waits[0] <= 61


def test_deadline_stops_before_a_wait_that_would_exceed_it():
    error = ConnectionError()
    error.retry_after = 60.0
    waits: list[float] = []
    with pytest.raises(ConnectionError):
        policy(waits, deadline=30.0).call(Flaky(5, error))
    assert waits == []


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def test_breaker_opens_fails_fast_then_recovers_through_one_probe():
    clock = Clock()
    breaker = CircuitBreaker("db", failures=3, reset_after=10, clock=clock)
    broken = Flaky(3)
    for _ in range(3):
        with pytest.raises(ConnectionError):
            breaker.call(broken)
    assert breaker.state == "open"
    with pytest.raises(Unavailable) as rejected:
        breaker.call(broken)
    assert broken.calls == 3, "an open circuit must not touch the dependency"
    assert rejected.value.retry_after == pytest.approx(10)

    clock.now = 10
    assert breaker.state == "half-open"
    assert breaker.call(broken) == "ok"
    assert breaker.state == "closed"


def test_failed_probe_reopens_and_only_one_probe_runs_at_a_time():
    clock = Clock()
    breaker = CircuitBreaker("db", failures=1, reset_after=10, clock=clock)
    with pytest.raises(ConnectionError):
        breaker.call(Flaky(1))
    clock.now = 10

    def probe() -> None:
        with pytest.raises(Unavailable):  # a second caller during the probe
            breaker.call(lambda: "second")
        raise ConnectionError

    with pytest.raises(ConnectionError):
        breaker.call(probe)
    assert breaker.state == "open"


def test_errors_that_prove_the_dependency_is_up_do_not_trip_the_breaker():
    breaker = CircuitBreaker("db", failures=1, trips_on=lambda e: isinstance(e, ConnectionError))
    for _ in range(5):
        with pytest.raises(ValueError, match="bad query"):
            breaker.call(Flaky(1, ValueError("bad query")))
    assert breaker.state == "closed"


def test_bulkhead_rejects_instead_of_queueing():
    bulkhead = Bulkhead("db", limit=1, max_wait=0.01)
    entered, release = threading.Event(), threading.Event()

    def occupy() -> None:
        entered.set()
        release.wait(5)

    worker = threading.Thread(target=lambda: bulkhead.call(occupy))
    worker.start()
    entered.wait(5)
    with pytest.raises(Unavailable):
        bulkhead.call(lambda: None)
    release.set()
    worker.join()
    assert bulkhead.call(lambda: "free") == "free"
