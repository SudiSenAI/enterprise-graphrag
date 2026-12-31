"""Neo4j access with one retry layer, a circuit breaker and a bounded number of concurrent queries."""

from __future__ import annotations

from typing import Any

from neo4j import GraphDatabase, Query, RoutingControl
from neo4j.exceptions import (
    AuthError,
    DriverError,
    Neo4jError,
    ServiceUnavailable,
    SessionExpired,
)

from rcc_graph.config import Neo4jSettings
from rcc_graph.resilience import Bulkhead, CircuitBreaker, RetryPolicy, Unavailable

Rows = list[dict[str, Any]]


def is_transient(error: BaseException) -> bool:
    if isinstance(error, AuthError):
        return False
    if isinstance(error, (Neo4jError, DriverError)):
        return error.is_retryable()
    return isinstance(error, OSError)


def is_outage(error: BaseException) -> bool:
    """Errors that say the server is gone, as opposed to a bad or slow query."""
    return isinstance(error, (ServiceUnavailable, SessionExpired, OSError))


class GraphClient:
    """``interactive`` clients fail fast for the API; pipeline clients wait out a restart."""

    def __init__(self, settings: Neo4jSettings, *, interactive: bool) -> None:
        self._database = settings.database
        self._timeout = settings.query_timeout_s if interactive else settings.write_timeout_s
        self._driver = GraphDatabase.driver(
            settings.uri,
            auth=(settings.user, settings.password.get_secret_value()),
            connection_timeout=5.0 if interactive else 15.0,
            connection_acquisition_timeout=5.0 if interactive else 60.0,
            max_connection_pool_size=settings.max_concurrency + 2,
            max_connection_lifetime=1800,
            liveness_check_timeout=60,
            max_transaction_retry_time=0,  # RetryPolicy is the only retry layer
            notifications_disabled_classifications=["UNRECOGNIZED"],
            user_agent="rcc-graph",
        )
        if interactive:
            self._policy = RetryPolicy("neo4j", is_transient, attempts=3, base=0.2, cap=2.0, deadline=8.0)
        else:
            self._policy = RetryPolicy("neo4j", is_transient, attempts=8, base=1.0, cap=30.0, deadline=240.0)
        self.breaker = CircuitBreaker("neo4j", failures=4, reset_after=15.0, trips_on=is_outage)
        self._bulkhead = Bulkhead("neo4j", limit=settings.max_concurrency, max_wait=2.0 if interactive else 60.0)

    def read(self, statement: str, **parameters: Any) -> Rows:
        return self._run(statement, parameters, RoutingControl.READ)

    def write(self, statement: str, **parameters: Any) -> Rows:
        """Only for idempotent statements: a lost acknowledgement leads to a second execution."""
        return self._run(statement, parameters, RoutingControl.WRITE)

    def _run(self, statement: str, parameters: dict[str, Any], routing: RoutingControl) -> Rows:
        query = Query(statement, timeout=self._timeout)

        def execute() -> Rows:
            records, _, _ = self._driver.execute_query(
                query, parameters_=parameters, routing_=routing, database_=self._database
            )
            return [dict(record) for record in records]

        try:
            return self._bulkhead.call(lambda: self.breaker.call(lambda: self._policy.call(execute)))
        except (ServiceUnavailable, SessionExpired, OSError) as error:
            raise Unavailable("neo4j", retry_after=10.0) from error

    def run_in_batches(self, statement: str, **parameters: Any) -> None:
        """Auto-commit execution, which ``CALL { ... } IN TRANSACTIONS`` requires."""

        def execute() -> None:
            with self._driver.session(database=self._database) as session:
                session.run(statement, parameters).consume()

        self._policy.call(execute)

    def close(self) -> None:
        self._driver.close()
