"""Unit tests for benchmarking math helpers and sandbox pgbench TPS parsing."""

from __future__ import annotations

import pytest

from app.engine.bench import _percentile, _sql_literal_for_type, _summarize_latencies
from app.sandbox.manager import _parse_pgbench_tps


def test_percentile_and_summary() -> None:
    vals = [10.0, 20.0, 30.0, 40.0, 50.0]
    assert _percentile(vals, 50.0) == 30.0
    assert _percentile(vals, 95.0) == 48.0
    assert _percentile([], 50.0) == 0.0
    assert _percentile([7.0], 95.0) == 7.0

    p50, p95, mean, stddev = _summarize_latencies(vals)
    assert p50 == 30.0
    assert p95 == 48.0
    assert mean == 30.0
    assert stddev > 0.0


def test_sql_literal_for_type() -> None:
    assert "::bigint" in _sql_literal_for_type("x", "integer", ":rval")
    assert "::numeric" in _sql_literal_for_type("x", "numeric(10,2)", ":rval")
    assert "TIMESTAMPTZ" in _sql_literal_for_type("created_at", "timestamp with time zone", ":rval")
    assert "% 2 = 0" in _sql_literal_for_type("active", "boolean", ":rval")
    assert _sql_literal_for_type("id", "uuid", ":rval") == "gen_random_uuid()"
    assert "'email_'" in _sql_literal_for_type("email", "text", ":rval")


def test_parse_pgbench_tps() -> None:
    sample = """
pgbench (16.6)
transaction type: /tmp/qc_bench.sql
number of transactions actually processed: 4120
latency average = 3.883 ms
tps = 1029.871234 (without initial connection time)
"""
    assert _parse_pgbench_tps(sample) == pytest.approx(1029.871234)

    with pytest.raises(RuntimeError):
        _parse_pgbench_tps("no tps line here")
