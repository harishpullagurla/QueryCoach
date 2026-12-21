"""Live integration tests for Phase 1 engine against demo-target (127.0.0.1:5433)."""

from __future__ import annotations

import os

import psycopg
import pytest

from app.engine.analyzer import analyze
from app.engine.collector import collect
from app.engine.plans import explain
from app.engine.preflight import run_preflight
from app.engine.safety import UnsafeSQLError, validate_read_only_select

DEMO_DSN = os.getenv(
    "DEMO_TARGET_RO_DSN",
    "postgresql://querycoach:querycoach_demo_pass@127.0.0.1:5433/demo_ecommerce",
)


@pytest.mark.integration
def test_live_preflight_on_demo_target() -> None:
    with psycopg.connect(DEMO_DSN) as conn:
        report = run_preflight(conn)
    assert report.ready is True
    assert report.pg_major == 16
    assert report.read_only_enforced is True
    assert report.pg_stat_statements_ready is True
    assert report.hypopg_available is True


@pytest.mark.integration
def test_live_collector_returns_ranked_queries() -> None:
    with psycopg.connect(DEMO_DSN) as conn:
        stats = collect(conn, limit=25)
    assert len(stats) > 0
    assert any("orders" in s.normalized_sql.lower() for s in stats)
    total_impact = sum(s.impact_pct for s in stats)
    assert 95.0 <= total_impact <= 105.0
    # Ensure utility/own queries were excluded
    assert all("pg_stat_statements" not in s.normalized_sql.lower() for s in stats)


@pytest.mark.integration
def test_live_explain_and_analyze_s1() -> None:
    sql = "SELECT * FROM orders WHERE customer_id = 105 ORDER BY created_at DESC LIMIT 20"
    with psycopg.connect(DEMO_DSN) as conn:
        est_plan = explain(conn, sql, analyze=False)
        assert est_plan.analyzed is False
        assert est_plan.total_cost > 1000.0

        actual_plan = explain(conn, sql, analyze=True)
        assert actual_plan.analyzed is True
        assert actual_plan.execution_time_ms is not None
        findings = analyze(actual_plan)
        types = {f.type for f in findings}
        assert "seq_scan_large_table" in types


@pytest.mark.integration
def test_live_explain_blocks_write_sql() -> None:
    with psycopg.connect(DEMO_DSN) as conn:
        with pytest.raises(UnsafeSQLError):
            explain(conn, "DELETE FROM orders WHERE id = 1", analyze=True)
        with pytest.raises(UnsafeSQLError):
            validate_read_only_select("DROP TABLE orders")
