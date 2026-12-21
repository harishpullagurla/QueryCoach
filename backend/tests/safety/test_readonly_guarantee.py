"""Read-only target safety guarantee tests (FR-08, NFR-01, US-06, docs section 9.1).

Wraps a live psycopg connection in a statement-logging proxy and proves that NO
DDL or DML statement (other than in-memory HypoPG session helpers) ever reaches
the target database across the entire target-facing engine flow.
"""

from __future__ import annotations

import os
import re
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.engine.analyzer import analyze
from app.engine.candidates import generate
from app.engine.collector import collect
from app.engine.hypo import evaluate as hypo_evaluate
from app.engine.metadata import (
    fetch_column_stats,
    fetch_existing_indexes,
    fetch_table_columns,
    fetch_table_row_estimates,
)
from app.engine.plans import explain
from app.engine.preflight import run_preflight
from app.engine.sqlparse_ext import extract
from app.main import app

DEMO_DSN = os.getenv(
    "DEMO_TARGET_RO_DSN",
    "postgresql://querycoach:querycoach_demo_pass@127.0.0.1:5433/demo_ecommerce",
)

# Forbidden SQL statements that must NEVER be sent to a target database.
_FORBIDDEN_RE = re.compile(
    r"\b(CREATE\s+TABLE|CREATE\s+INDEX|CREATE\s+UNIQUE\s+INDEX|DROP\s+TABLE|DROP\s+INDEX|"
    r"ALTER\s+TABLE|TRUNCATE|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|"
    r"GRANT\s+|REVOKE\s+|COPY\s+)\b",
    re.IGNORECASE,
)


class LoggingCursorProxy:
    def __init__(self, real_cursor: Any, log: list[str]) -> None:
        self._cur = real_cursor
        self._log = log

    def execute(self, query: Any, params: Any = None, *args: Any, **kwargs: Any) -> Any:
        sql_text = str(query)
        self._log.append(sql_text)
        if params is not None:
            return self._cur.execute(query, params, *args, **kwargs)
        return self._cur.execute(query, *args, **kwargs)

    def fetchone(self) -> Any:
        return self._cur.fetchone()

    def fetchall(self) -> Any:
        return self._cur.fetchall()

    def __enter__(self) -> LoggingCursorProxy:
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self._cur.close()


class LoggingConnectionProxy:
    """Statement-logging proxy mimicking a psycopg Connection."""

    def __init__(self, real_conn: psycopg.Connection[Any]) -> None:
        self._conn = real_conn
        self.executed_sql: list[str] = []

    def cursor(self, *args: Any, **kwargs: Any) -> LoggingCursorProxy:
        return LoggingCursorProxy(self._conn.cursor(*args, **kwargs), self.executed_sql)

    def rollback(self) -> None:
        self._conn.rollback()

    def commit(self) -> None:
        raise AssertionError("Engine must NEVER call commit() on a target connection!")


@pytest.mark.safety
def test_target_facing_pipeline_sends_zero_ddl_or_dml() -> None:
    sql = "SELECT * FROM orders WHERE customer_id = 105 ORDER BY created_at DESC LIMIT 20"
    with psycopg.connect(DEMO_DSN) as raw_conn:
        proxy = LoggingConnectionProxy(raw_conn)

        report = run_preflight(proxy)
        assert report.ready is True

        _stats = collect(proxy, limit=20)
        tables = [t.name for t in extract(sql).tables]
        schema = fetch_table_columns(proxy, tables)
        ests = fetch_table_row_estimates(proxy, tables)
        col_stats = fetch_column_stats(proxy, tables)
        existing = fetch_existing_indexes(proxy, tables)

        plan = explain(proxy, sql, analyze=False)
        _findings = analyze(plan, table_row_estimates=ests)

        features = extract(sql, schema=schema)
        batch = generate(features, stats=col_stats, existing=existing)
        _shortlist, _all, _base = hypo_evaluate(proxy, sql, batch.candidates)

    assert len(proxy.executed_sql) > 10
    for stmt in proxy.executed_sql:
        # Note: hypopg_create_index takes a literal string parameter %s; the SQL sent
        # to Postgres is SELECT indexrelid, indexname FROM hypopg_create_index(%s).
        match = _FORBIDDEN_RE.search(stmt)
        assert match is None, f"Forbidden SQL reached target: {stmt!r}"


@pytest.mark.safety
@pytest.mark.parametrize(
    "bad_sql",
    [
        "DROP TABLE orders",
        "DELETE FROM orders WHERE id = 1",
        "SELECT * FROM orders; DROP TABLE orders;",
        "WITH d AS (DELETE FROM orders RETURNING id) SELECT * FROM d",
        "CREATE INDEX idx_bad ON orders (customer_id)",
        "INSERT INTO customers (email) VALUES ('evil@example.com')",
    ],
)
def test_api_rejects_unsafe_sql_before_enqueueing(bad_sql: str) -> None:
    import uuid

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.db.base import Base
    from app.db.models import Connection
    from app.db.session import get_db

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_local = sessionmaker(bind=engine, expire_on_commit=False)
    conn_id = uuid.uuid4()
    with session_local() as seed_db:
        seed_db.add(
            Connection(
                id=conn_id,
                name="mock",
                host="localhost",
                port=5432,
                dbname="db",
                username="ro",
                password_enc="enc",
                sslmode="disable",
                status="ready",
            )
        )
        seed_db.commit()

    def _override_db() -> Any:
        with session_local() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    try:
        res = TestClient(app).post(
            "/api/v1/analyses",
            json={"connection_id": str(conn_id), "sql": bad_sql},
        )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert res.status_code == 400
    assert res.json()["error"]["code"] == "unsafe_sql"
