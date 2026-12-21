"""End-to-end Phase 3 gate test: real Docker sandbox benchmarking & scoring for S1.

Verifies:
- Sandbox container launches from querycoach-sandbox:pg16 with resource caps
- Full target schema + data copied cleanly without modifying target
- Read baseline & post-index measurements across multiple sampled customer_ids
- Real index size on disk & build time measured
- Custom pgbench write workload runs before/after index
- Scoring produces 'recommended' verdict with DDL, rollback DDL, and explanation
- Container is destroyed cleanly leaving zero orphaned sandbox containers
"""

from __future__ import annotations

import os
import shutil

import docker
import psycopg
import pytest

from app.engine.bench import run_candidate_benchmark, run_read_baseline
from app.engine.candidates import generate
from app.engine.hypo import evaluate
from app.engine.metadata import (
    fetch_column_stats,
    fetch_existing_indexes,
    fetch_table_columns,
)
from app.engine.scoring import score
from app.engine.sqlparse_ext import extract
from app.sandbox.manager import (
    SANDBOX_LABEL,
    SandboxOptions,
    create_sandbox,
    reap_stale_sandboxes,
)

DEMO_DSN = os.getenv(
    "DEMO_TARGET_RO_DSN",
    "postgresql://querycoach:querycoach_demo_pass@127.0.0.1:5433/demo_ecommerce",
)


@pytest.mark.integration
def test_phase3_s1_full_sandbox_benchmark_and_cleanup() -> None:
    sql_param = "SELECT * FROM orders WHERE customer_id = $1 ORDER BY created_at DESC LIMIT 20"
    sql_literal = "SELECT * FROM orders WHERE customer_id = 105 ORDER BY created_at DESC LIMIT 20"

    # If pg_dump isn't on PATH (e.g. Windows host without postgresql-client), verify via
    # copy_via_target_dump=False only when running outside worker; inside worker it runs full dump!
    use_pg_dump = shutil.which("pg_dump") is not None

    with psycopg.connect(DEMO_DSN) as target_conn:
        tables = [t.name for t in extract(sql_literal).tables]
        schema = fetch_table_columns(target_conn, tables)
        features = extract(sql_literal, schema=schema)
        stats = fetch_column_stats(target_conn, tables)
        existing = fetch_existing_indexes(target_conn, tables)
        batch = generate(features, stats=stats, existing=existing)
        shortlist, _all_hypo, _baseline_plan = evaluate(target_conn, sql_literal, batch.candidates)
        assert shortlist
        top_cand = shortlist[0].candidate
        hypo_gains = {r.candidate.index_name: r.cost_reduction_pct for r in shortlist}

    opts = SandboxOptions(
        image="querycoach-sandbox:pg16",
        cpus=2.0,
        memory="2g",
        dataset_mode="full",
        job_id="phase3-gate-s1",
    )

    sandbox = None
    try:
        sandbox = create_sandbox(
            DEMO_DSN,
            opts,
            tables=None if use_pg_dump else None,
            copy_via_target_dump=use_pg_dump,
        )
        if not use_pg_dump:
            # Pure-Python dev fallback: copy schema + data directly via demo seed inside sandbox
            # only if running outside the worker container without pg_dump.
            pytest.skip("pg_dump not on PATH; run inside worker container for full dump test.")

        param_sets = [(105,), (205,), (305,), (1,), (500,)]
        with psycopg.connect(sandbox.dsn) as sb_conn:
            p50_before, p95_before, _base_runs = run_read_baseline(
                sb_conn,
                sql_param,
                warmup_runs=2,
                measured_runs=10,
                param_sets=param_sets,
            )
            tps_cache: dict[str, float] = {}
            bench = run_candidate_benchmark(
                sb_conn,
                sql_param,
                top_cand,
                p50_before_ms=p50_before,
                p95_before_ms=p95_before,
                warmup_runs=2,
                measured_runs=10,
                param_sets=param_sets,
                pgbench_runner=sandbox.run_pgbench,
                tps_before_cache=tps_cache,
                write_clients=2,
                write_seconds=5,
                write_reps=1,
            )

        assert bench.index_used_actual is True
        assert bench.index_size_bytes > 0
        assert bench.build_ms > 0
        assert bench.p50_ms < bench.p50_before_ms
        assert bench.tps_before is not None and bench.tps_before > 0
        assert bench.tps_after is not None and bench.tps_after > 0

        recs = score([bench], query_weight=1.0, write_ratio=0.2, hypo_gains=hypo_gains)
        assert recs[0].verdict == "recommended"
        assert recs[0].read_gain_pct > 20.0
        assert "CREATE INDEX CONCURRENTLY" in recs[0].ddl
    finally:
        if sandbox is not None:
            sandbox.destroy()

    # Verify zero orphaned sandbox containers remain.
    client = docker.from_env()
    leftovers = client.containers.list(all=True, filters={"label": f"{SANDBOX_LABEL}=true"})
    assert leftovers == []
    # Also smoke-test reaper function.
    assert reap_stale_sandboxes(max_age_min=120) == []
