"""Sandbox read & write benchmarking engine (FR-18, FR-19, FR-20, NFR-07, docs 5.5).

Pure-Python module: receives a sandbox psycopg connection and an optional pgbench
runner callback so app/engine/ stays free of Docker imports.
"""

from __future__ import annotations

import math
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.engine.models import BenchmarkResult, BenchmarkRunRecord, Candidate, Plan
from app.engine.placeholders import bind_positional_params
from app.engine.plans import explain, iter_nodes

PgbenchRunner = Callable[[str, int, int], float]  # (script_text, clients, seconds) -> tps


@dataclass(frozen=True)
class WriteScriptSpec:
    """Constraint-aware pgbench custom script generated from sandbox table metadata."""

    table_name: str
    script: str
    description: str


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (pct / 100.0) * (len(ordered) - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return ordered[lo]
    weight = rank - lo
    return ordered[lo] + (ordered[hi] - ordered[lo]) * weight


def _summarize_latencies(values: list[float]) -> tuple[float, float, float, float]:
    """Return (p50, p95, mean, stddev) rounded to 4 decimals."""
    if not values:
        return (0.0, 0.0, 0.0, 0.0)
    p50 = _percentile(values, 50.0)
    p95 = _percentile(values, 95.0)
    mean = statistics.fmean(values)
    stddev = statistics.stdev(values) if len(values) > 1 else 0.0
    return (round(p50, 4), round(p95, 4), round(mean, 4), round(stddev, 4))


def _prepare_read_sql(
    sql: str, params: tuple[Any, ...] | list[Any] | None
) -> tuple[str, tuple[Any, ...] | None]:
    cleaned = sql.strip().rstrip(";")
    if params:
        bound_sql, bound_params = bind_positional_params(cleaned, params)
        return bound_sql, bound_params
    return cleaned, None


def _execute_read_runs(
    conn: Any,
    sql: str,
    *,
    warmup_runs: int,
    measured_runs: int,
    param_sets: list[tuple[Any, ...]] | None,
    candidate_index_name: str | None,
    cache_mode: str,
    statement_timeout_ms: int,
) -> tuple[list[float], list[BenchmarkRunRecord]]:
    """Execute warm-up + measured SELECT runs and return (latencies_ms, raw_records)."""
    timeout_int = max(100, int(statement_timeout_ms))

    def _run_once(params: tuple[Any, ...] | None) -> float:
        exec_sql, bound_params = _prepare_read_sql(sql, params)
        with conn.cursor() as cur:
            cur.execute(f"SET LOCAL statement_timeout = '{timeout_int}ms'")
            t0 = time.perf_counter()
            if bound_params is not None:
                cur.execute(exec_sql, bound_params)
            else:
                cur.execute(exec_sql)
            cur.fetchall()
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
        conn.rollback()
        return elapsed_ms

    for idx in range(warmup_runs):
        params = param_sets[idx % len(param_sets)] if param_sets else None
        _run_once(params)

    latencies: list[float] = []
    records: list[BenchmarkRunRecord] = []
    for idx in range(measured_runs):
        set_idx = idx % len(param_sets) if param_sets else 0
        params = param_sets[set_idx] if param_sets else None
        ms = _run_once(params)
        latencies.append(ms)
        records.append(
            BenchmarkRunRecord(
                kind="read",
                run_no=idx + 1,
                value=round(ms, 4),
                unit="ms",
                candidate_index_name=candidate_index_name,
                param_json={"set_index": set_idx + 1, "redacted": True} if params else None,
                cache_mode=cache_mode,
            )
        )
    return latencies, records


def _plan_uses_real_index(plan: Plan, index_name: str) -> bool:
    target = index_name.lower()
    return any(n.index_name and n.index_name.lower() == target for n in iter_nodes(plan.root))


def _sql_literal_for_type(col_name: str, data_type: str, seed_expr: str) -> str:
    """Return a safe PostgreSQL expression for pgbench custom scripts."""
    dt = data_type.lower()
    if dt in {"smallint", "integer", "bigint", "int2", "int4", "int8"}:
        return f"({seed_expr})::bigint"
    if dt.startswith(("numeric", "decimal", "real", "double precision", "float4", "float8")):
        return f"({seed_expr})::numeric"
    if dt == "boolean":
        return f"(({seed_expr}) % 2 = 0)"
    if "timestamp" in dt:
        return f"(TIMESTAMPTZ '2025-01-01 00:00:00+00' + (({seed_expr}) || ' seconds')::interval)"
    if dt == "date":
        return f"(DATE '2025-01-01' + (({seed_expr}) % 365))"
    if dt == "uuid":
        return "gen_random_uuid()"
    return f"('qc_' || '{col_name}_' || ({seed_expr})::text)"


def build_write_script(conn: Any, candidate: Candidate) -> WriteScriptSpec | None:
    """Introspect sandbox table schema/constraints and emit a valid pgbench write script.

    Generates an UPDATE on an existing row's primary key touching the candidate's
    indexed columns plus an INSERT/DELETE pair using valid FK parent IDs and
    non-colliding synthetic values so pgbench succeeds on real schemas.
    """
    table = candidate.table_name
    with conn.cursor() as cur:
        # 1. Columns and defaults
        cur.execute(
            """
            SELECT
                a.attname,
                pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type,
                a.attnotnull,
                pg_get_expr(d.adbin, d.adrelid) AS col_default,
                a.attidentity
            FROM pg_attribute a
            JOIN pg_class c ON c.oid = a.attrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
            WHERE n.nspname = ANY(current_schemas(false))
              AND LOWER(c.relname) = LOWER(%s)
              AND a.attnum > 0
              AND NOT a.attisdropped
            ORDER BY a.attnum
            """,
            (table,),
        )
        col_rows = cur.fetchall()
        if not col_rows:
            return None

        # 2. Single-column primary key
        cur.execute(
            """
            SELECT a.attname
            FROM pg_index ix
            JOIN pg_class c ON c.oid = ix.indrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = ANY(ix.indkey)
            WHERE n.nspname = ANY(current_schemas(false))
              AND LOWER(c.relname) = LOWER(%s)
              AND ix.indisprimary
            """,
            (table,),
        )
        pk_cols = [str(r[0]) for r in cur.fetchall()]
        if len(pk_cols) != 1:
            return None
        pk_col = pk_cols[0]

        # 3. Single-column foreign keys -> sample valid parent IDs from sandbox
        cur.execute(
            """
            SELECT
                a.attname AS col_name,
                rc.relname AS ref_table,
                ra.attname AS ref_col
            FROM pg_constraint con
            JOIN pg_class c ON c.oid = con.conrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_class rc ON rc.oid = con.confrelid
            JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = con.conkey[1]
            JOIN pg_attribute ra ON ra.attrelid = rc.oid AND ra.attnum = con.confkey[1]
            WHERE con.contype = 'f'
              AND array_length(con.conkey, 1) = 1
              AND n.nspname = ANY(current_schemas(false))
              AND LOWER(c.relname) = LOWER(%s)
            """,
            (table,),
        )
        fk_map: dict[str, tuple[str, str]] = {
            str(r[0]).lower(): (str(r[1]), str(r[2])) for r in cur.fetchall()
        }

        # Read pk min/max so UPDATE targets real rows.
        cur.execute(f'SELECT MIN("{pk_col}"), MAX("{pk_col}") FROM "{table}"')
        bounds = cur.fetchone()
        if not bounds or bounds[0] is None or bounds[1] is None:
            return None
        pk_min, pk_max = int(bounds[0]), int(bounds[1])

        fk_exprs: dict[str, str] = {}
        for fk_col, (ref_tbl, ref_col) in fk_map.items():
            cur.execute(f'SELECT MIN("{ref_col}"), MAX("{ref_col}") FROM "{ref_tbl}"')
            fb = cur.fetchone()
            if fb and fb[0] is not None and fb[1] is not None:
                span = max(1, int(fb[1]) - int(fb[0]) + 1)
                fk_exprs[fk_col] = f"({int(fb[0])} + ((:rval) % {span}))"
            else:
                return None

    col_types: dict[str, str] = {}
    insert_cols: list[str] = []
    insert_vals: list[str] = []
    indexed_names = [c.name.lower() for c in candidate.columns]

    for attname, data_type, attnotnull, col_default, attidentity in col_rows:
        cname = str(attname)
        clow = cname.lower()
        dtype = str(data_type)
        col_types[clow] = dtype
        has_auto = bool(attidentity) or (col_default is not None)
        if clow == pk_col.lower() and has_auto:
            continue
        if not attnotnull and clow not in indexed_names and clow not in fk_exprs:
            continue

        insert_cols.append(f'"{cname}"')
        if clow in fk_exprs:
            insert_vals.append(fk_exprs[clow])
        else:
            # Handle fixed-width CHAR(n) safely
            if dtype.lower().startswith("character("):
                insert_vals.append("'USD'")
            else:
                insert_vals.append(_sql_literal_for_type(clow, dtype, ":rval"))

    # UPDATE touches the first non-PK indexed column (or all non-PK indexed columns).
    update_assignments: list[str] = []
    for col in candidate.columns:
        clow = col.name.lower()
        if clow == pk_col.lower():
            continue
        if clow in fk_exprs:
            val_expr = fk_exprs[clow]
        elif col_types.get(clow, "").lower().startswith("character("):
            val_expr = "'USD'"
        else:
            val_expr = _sql_literal_for_type(clow, col_types.get(clow, "text"), ":rval")
        update_assignments.append(f'"{col.name}" = {val_expr}')

    span = max(1, pk_max - pk_min + 1)
    lines = [
        f"\\set target_id random({pk_min}, {pk_min + span - 1})",
        "\\set rval random(1, 10000000)",
        "BEGIN;",
    ]
    if update_assignments:
        lines.append(
            f'UPDATE "{table}" SET {", ".join(update_assignments)} WHERE "{pk_col}" = :target_id;'
        )
    if insert_cols:
        lines.append(
            f'WITH ins AS (INSERT INTO "{table}" ({", ".join(insert_cols)}) '
            f'VALUES ({", ".join(insert_vals)}) RETURNING "{pk_col}") '
            f'DELETE FROM "{table}" WHERE "{pk_col}" IN (SELECT "{pk_col}" FROM ins);'
        )
    lines.append("COMMIT;")

    return WriteScriptSpec(
        table_name=table,
        script="\n".join(lines) + "\n",
        description=f"UPDATE indexed cols + INSERT/DELETE cycle on {table}",
    )


def run_read_baseline(
    conn: Any,
    sql: str,
    *,
    warmup_runs: int = 3,
    measured_runs: int = 20,
    param_sets: list[tuple[Any, ...]] | None = None,
    cache_mode: str = "warm",
    statement_timeout_ms: int = 30_000,
) -> tuple[float, float, list[BenchmarkRunRecord]]:
    """Measure baseline query latency inside the sandbox before creating any candidate index."""
    latencies, records = _execute_read_runs(
        conn,
        sql,
        warmup_runs=warmup_runs,
        measured_runs=measured_runs,
        param_sets=param_sets,
        candidate_index_name=None,
        cache_mode=cache_mode,
        statement_timeout_ms=statement_timeout_ms,
    )
    p50, p95, _mean, _std = _summarize_latencies(latencies)
    return p50, p95, records


def run_candidate_benchmark(
    conn: Any,
    sql: str,
    candidate: Candidate,
    *,
    p50_before_ms: float,
    p95_before_ms: float,
    warmup_runs: int = 3,
    measured_runs: int = 20,
    param_sets: list[tuple[Any, ...]] | None = None,
    cache_mode: str = "warm",
    statement_timeout_ms: int = 30_000,
    pgbench_runner: PgbenchRunner | None = None,
    tps_before_cache: dict[str, float] | None = None,
    write_clients: int = 8,
    write_seconds: int = 15,
    write_reps: int = 2,
    build_timeout_ms: int = 120_000,
) -> BenchmarkResult:
    """Create candidate index in sandbox, measure read/size/build/write cost, then drop it."""
    warnings: list[str] = []
    raw_runs: list[BenchmarkRunRecord] = []
    table = candidate.table_name
    idx_name = candidate.index_name

    # Plain CREATE INDEX inside sandbox only (never CONCURRENTLY inside tx/benchmark).
    cols_sql = ", ".join(c.to_sql() for c in candidate.columns)
    create_sql = f'CREATE INDEX "{idx_name}" ON "{table}" ({cols_sql})'
    drop_sql = f'DROP INDEX IF EXISTS "{idx_name}"'

    # Prepare write benchmark script and cache baseline write TPS per table (avoids redundant work).
    write_spec: WriteScriptSpec | None = None
    tps_before: float | None = None
    if pgbench_runner is not None:
        write_spec = build_write_script(conn, candidate)
        conn.rollback()
        if write_spec is not None:
            cache = tps_before_cache if tps_before_cache is not None else {}
            if table in cache:
                tps_before = cache[table]
            else:
                base_tps_runs: list[float] = []
                for rep in range(write_reps):
                    tps = pgbench_runner(write_spec.script, write_clients, write_seconds)
                    base_tps_runs.append(tps)
                    raw_runs.append(
                        BenchmarkRunRecord(
                            kind="write",
                            run_no=rep + 1,
                            value=round(tps, 2),
                            unit="tps",
                            candidate_index_name=None,
                            cache_mode=cache_mode,
                        )
                    )
                tps_before = round(statistics.median(base_tps_runs), 2)
                cache[table] = tps_before
        else:
            warnings.append(f"Write benchmark skipped: could not build safe script for {table}.")

    # Warn on small tables (< 10k rows) per docs section 5.7.
    with conn.cursor() as cur:
        cur.execute(
            "SELECT GREATEST(reltuples, 0)::bigint FROM pg_class WHERE relname = %s LIMIT 1",
            (table,),
        )
        row_est = cur.fetchone()
        if row_est and int(row_est[0]) < 10_000:
            warnings.append(
                f"Table {table} has only ~{int(row_est[0]):,} rows; planner may prefer Seq Scan."
            )
    conn.rollback()

    try:
        # Build index (autocommit/commit so subsequent ANALYZE and pgbench sessions see it).
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(f"SET statement_timeout = '{max(1000, int(build_timeout_ms))}ms'")
            t0 = time.perf_counter()
            cur.execute(create_sql)
            build_ms = (time.perf_counter() - t0) * 1000.0
            cur.execute("RESET statement_timeout")
            cur.execute(f'ANALYZE "{table}"')
            cur.execute("SELECT pg_relation_size(%s), pg_relation_size(%s)", (idx_name, table))
            sizes = cur.fetchone()
            index_size_bytes = int(sizes[0]) if sizes and sizes[0] is not None else 0
            table_size_bytes = int(sizes[1]) if sizes and sizes[1] is not None else 0
        conn.autocommit = False

        # Verify actual planner usage across all supplied parameter sets in sandbox.
        plan_param_sets: list[tuple[Any, ...] | None] = (
            list(param_sets) if param_sets else [None]
        )
        actual_plans = [
            explain(
                conn,
                sql,
                analyze=True,
                params=pset,
                statement_timeout_ms=statement_timeout_ms,
                sandbox=True,
            )
            for pset in plan_param_sets
        ]
        used_plans = [p for p in actual_plans if _plan_uses_real_index(p, idx_name)]
        index_used = bool(used_plans)
        actual_plan = used_plans[0] if used_plans else actual_plans[0]

        # Measured read runs.
        latencies, read_records = _execute_read_runs(
            conn,
            sql,
            warmup_runs=warmup_runs,
            measured_runs=measured_runs,
            param_sets=param_sets,
            candidate_index_name=idx_name,
            cache_mode=cache_mode,
            statement_timeout_ms=statement_timeout_ms,
        )
        raw_runs.extend(read_records)
        p50_ms, p95_ms, mean_ms, stddev_ms = _summarize_latencies(latencies)

        # Write benchmark WITH candidate index.
        tps_after: float | None = None
        write_overhead_pct: float | None = None
        if pgbench_runner is not None and write_spec is not None and tps_before is not None:
            after_tps_runs: list[float] = []
            for rep in range(write_reps):
                tps = pgbench_runner(write_spec.script, write_clients, write_seconds)
                after_tps_runs.append(tps)
                raw_runs.append(
                    BenchmarkRunRecord(
                        kind="write",
                        run_no=rep + 1,
                        value=round(tps, 2),
                        unit="tps",
                        candidate_index_name=idx_name,
                        cache_mode=cache_mode,
                    )
                )
            tps_after = round(statistics.median(after_tps_runs), 2)
            if tps_before > 0:
                write_overhead_pct = round(((tps_before - tps_after) / tps_before) * 100.0, 2)

        return BenchmarkResult(
            candidate=Candidate(
                table_name=candidate.table_name,
                columns=candidate.columns,
                origin_rule=candidate.origin_rule,
                index_name=candidate.index_name,
                ddl=candidate.ddl,
                rollback_ddl=candidate.rollback_ddl,
                status="benchmarked",
                status_reason=None if index_used else "Unused in practice by sandbox planner.",
            ),
            p50_before_ms=round(p50_before_ms, 4),
            p95_before_ms=round(p95_before_ms, 4),
            p50_ms=p50_ms,
            p95_ms=p95_ms,
            mean_ms=mean_ms,
            stddev_ms=stddev_ms,
            index_used_actual=index_used,
            index_size_bytes=index_size_bytes,
            table_size_bytes=table_size_bytes,
            build_ms=round(build_ms, 2),
            tps_before=tps_before,
            tps_after=tps_after,
            write_overhead_pct=write_overhead_pct,
            cache_mode=cache_mode,
            actual_plan=actual_plan,
            raw_runs=tuple(raw_runs),
            warnings=tuple(warnings),
        )
    finally:
        # Always drop candidate index so subsequent candidates test the exact same baseline.
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute("RESET statement_timeout")
                cur.execute(drop_sql)
        finally:
            conn.autocommit = False
