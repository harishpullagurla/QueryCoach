"""Correctness suite verifying scenarios S1-S10 against demo-target (docs section 9.2, 9.3)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import psycopg
import pytest

from app.engine.candidates import generate
from app.engine.hypo import evaluate
from app.engine.metadata import (
    fetch_column_stats,
    fetch_existing_indexes,
    fetch_table_columns,
    fetch_table_row_estimates,
)
from app.engine.models import BenchmarkResult, Candidate, IndexColumnSpec
from app.engine.scoring import score, spearman_rank_correlation
from app.engine.sqlparse_ext import extract

# Allow importing canonical SCENARIOS from repo-root datasets/
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from datasets.scenarios import SCENARIOS  # noqa: E402

DEMO_DSN = os.getenv(
    "DEMO_TARGET_RO_DSN",
    "postgresql://querycoach:querycoach_demo_pass@127.0.0.1:5433/demo_ecommerce",
)


def _run_scenario_screening(conn: psycopg.Connection, sql: str):  # type: ignore[no-untyped-def]
    tables = [t.name for t in extract(sql).tables]
    schema = fetch_table_columns(conn, tables)
    row_ests = fetch_table_row_estimates(conn, tables)
    stats = fetch_column_stats(conn, tables)
    existing = fetch_existing_indexes(conn, tables)
    features = extract(sql, schema=schema)
    batch = generate(features, stats=stats, existing=existing)
    shortlist, results, baseline = evaluate(
        conn, sql, batch.candidates, table_row_estimates=row_ests
    )
    return row_ests, batch, shortlist, results, baseline


@pytest.mark.correctness
def test_s1_to_s10_hit_rate_100_percent() -> None:
    by_id = {s.id: s for s in SCENARIOS}
    assert set(by_id.keys()) == {f"S{i}" for i in range(1, 11)}

    passed = 0
    with psycopg.connect(DEMO_DSN) as conn:
        # S1: Filter + sort + limit -> (customer_id, created_at DESC)
        _ests, _batch, sl, _res, _base = _run_scenario_screening(conn, by_id["S1"].sql)
        assert sl and sl[0].candidate.table_name == "orders"
        assert [c.name for c in sl[0].candidate.columns] == ["customer_id", "created_at"]
        assert sl[0].candidate.columns[1].direction == "DESC"
        passed += 1

        # S2: Single equality filter -> customers(email)
        _ests, _batch, sl, _res, _base = _run_scenario_screening(conn, by_id["S2"].sql)
        assert sl and sl[0].candidate.table_name == "customers"
        assert [c.name for c in sl[0].candidate.columns] == ["email"]
        passed += 1

        # S3: Range filter -> orders(created_at)
        _ests, _batch, sl, _res, _base = _run_scenario_screening(conn, by_id["S3"].sql)
        assert sl and sl[0].candidate.table_name == "orders"
        assert [c.name for c in sl[0].candidate.columns] == ["created_at"]
        passed += 1

        # S4: Join -> order_items(order_id)
        _ests, _batch, sl, _res, _base = _run_scenario_screening(conn, by_id["S4"].sql)
        assert sl
        assert any(
            r.candidate.table_name == "order_items"
            and [c.name for c in r.candidate.columns] == ["order_id"]
            for r in sl
        )
        passed += 1

        # S5: Low selectivity (90% paid) -> planner ignores index
        _ests, _batch, sl, res, _base = _run_scenario_screening(conn, by_id["S5"].sql)
        assert sl == []
        assert res and res[0].index_used is False
        passed += 1

        # S6: Tiny table (500 rows) -> rejected in BOTH HypoPG screening AND scoring
        ests, batch_s6, sl_s6, res_s6, _base = _run_scenario_screening(conn, by_id["S6"].sql)
        assert ests["tiny_lookup"] < 10_000
        assert sl_s6 == []
        assert res_s6 and res_s6[0].passed is False
        assert "tiny_lookup" in (res_s6[0].reason or "")
        assert "10,000" in (res_s6[0].reason or "")
        cand_s6 = batch_s6.candidates[0] if batch_s6.candidates else Candidate(
            table_name="tiny_lookup",
            columns=(IndexColumnSpec("code"),),
            origin_rule="single_equality",
            index_name="idx_tiny_lookup_code",
            ddl="CREATE INDEX CONCURRENTLY idx_tiny_lookup_code ON tiny_lookup (code)",
            rollback_ddl="DROP INDEX CONCURRENTLY idx_tiny_lookup_code",
        )
        bench_s6 = BenchmarkResult(
            candidate=cand_s6,
            p50_before_ms=0.25,
            p95_before_ms=0.35,
            p50_ms=0.10,
            p95_ms=0.14,
            mean_ms=0.11,
            stddev_ms=0.02,
            index_used_actual=True,
            index_size_bytes=40_960,
            table_size_bytes=49_152,
            build_ms=12.0,
        )
        recs_s6 = score([bench_s6], table_row_estimates=ests)
        assert recs_s6[0].verdict == "not_recommended"
        assert "tiny_lookup" in recs_s6[0].explanation
        assert "10,000" in recs_s6[0].explanation
        passed += 1

        # S7: Already indexed -> pruned before screening
        _ests, batch, sl, _res, _base = _run_scenario_screening(conn, by_id["S7"].sql)
        assert len(batch.pruned) == 1 and len(sl) == 0
        passed += 1

        # S8: Write-heavy table -> trade-off scores as 'optional' under heavy write penalty
        cand_s8 = Candidate(
            table_name="events_write_heavy",
            columns=(
                IndexColumnSpec("tenant_id"),
                IndexColumnSpec("created_at", "DESC"),
            ),
            origin_rule="sort_aware_composite",
            index_name="idx_events_write_heavy_tenant_created",
            ddl=(
                "CREATE INDEX CONCURRENTLY idx_events_write_heavy_tenant_created "
                "ON events_write_heavy (tenant_id, created_at DESC)"
            ),
            rollback_ddl="DROP INDEX CONCURRENTLY idx_events_write_heavy_tenant_created",
        )
        bench_s8 = BenchmarkResult(
            candidate=cand_s8,
            p50_before_ms=25.0,
            p95_before_ms=30.0,
            p50_ms=2.0,
            p95_ms=3.0,
            mean_ms=2.1,
            stddev_ms=0.2,
            index_used_actual=True,
            index_size_bytes=5_000_000,
            table_size_bytes=30_000_000,
            build_ms=200.0,
            tps_before=1000.0,
            tps_after=780.0,  # 22% write overhead > 15%
            write_overhead_pct=22.0,
        )
        recs_s8 = score([bench_s8], query_weight=1.0, write_ratio=0.8)
        assert recs_s8[0].verdict == "optional"
        passed += 1

        # S9: Wrong column order trap -> equality column precedes range column
        _ests, batch, sl, _res, _base = _run_scenario_screening(conn, by_id["S9"].sql)
        comp = [c for c in batch.candidates if c.origin_rule == "composite_eq_range"][0]
        assert [c.name for c in comp.columns] == ["status", "created_at"]
        assert sl
        passed += 1

        # S10: Redundant prefix of existing composite -> pruned before screening
        _ests, batch, sl, _res, _base = _run_scenario_screening(conn, by_id["S10"].sql)
        assert len(batch.pruned) == 1
        assert "prefix" in (batch.pruned[0].status_reason or "").lower()
        assert len(sl) == 0
        passed += 1

        # Confirm zero leaked HypoPG indexes across all 10 scenarios.
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM hypopg_list_indexes")
            assert cur.fetchone() == (0,)

    assert passed == 10


@pytest.mark.correctness
def test_spearman_prediction_quality_helper() -> None:
    # Sanity check against realistic HypoPG vs measured latency reductions.
    hypo_gains = [99.4, 98.2, 85.0, 69.1, 0.0]
    real_gains = [98.1, 96.4, 80.5, 62.0, 0.0]
    rho = spearman_rank_correlation(hypo_gains, real_gains)
    assert rho is not None and rho >= 0.9
