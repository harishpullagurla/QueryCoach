"""Authoritative analysis job runner executed by the RQ worker (FR-27, NFR-11, NFR-12).

RQ acts strictly as a lightweight trigger; all job status, stage transitions,
cancellation flags, timings, and durable log events are stored in the app DB.
"""

from __future__ import annotations

import contextlib
import json
import os
import platform
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import psycopg
import redis
import sqlglot
import structlog
from rq import Queue
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import CredentialBox
from app.db.models import (
    AnalysisJob,
    BenchmarkRun,
    BenchmarkSummary,
    CandidateIndex,
    Connection,
    Environment,
    HypoResult,
    JobEvent,
    PlanFinding,
    PlanSnapshot,
    QueryFingerprint,
    Recommendation,
)
from app.db.session import get_session_factory
from app.engine.analyzer import analyze
from app.engine.bench import run_candidate_benchmark, run_read_baseline
from app.engine.candidates import generate
from app.engine.hypo import evaluate as hypo_evaluate
from app.engine.metadata import (
    fetch_column_stats,
    fetch_existing_indexes,
    fetch_table_columns,
    fetch_table_row_estimates,
)
from app.engine.models import BenchmarkResult, Candidate
from app.engine.models import HypoResult as HypoResultModel
from app.engine.plans import explain, iter_nodes
from app.engine.preflight import get_pg_version_info
from app.engine.scoring import score
from app.engine.sqlparse_ext import extract
from app.sandbox.manager import Sandbox, SandboxOptions, create_sandbox, reap_stale_sandboxes

log = get_logger(__name__)


class JobCancelledError(RuntimeError):
    """Raised when a running job observes cancel_requested=True."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _build_target_dsn(conn_row: Connection, password: str) -> str:
    from urllib.parse import quote

    user = quote(conn_row.username, safe="")
    pwd = quote(password, safe="")
    db = quote(conn_row.dbname, safe="")
    return (
        f"postgresql://{user}:{pwd}@{conn_row.host}:{conn_row.port}/{db}"
        f"?sslmode={conn_row.sslmode}"
    )


def _detect_sandbox_network(default_net: str | None) -> str | None:
    if default_net:
        return default_net
    # When running inside Docker Compose, attach sandbox to the worker's own network
    # so sibling container DNS/IP connectivity works without localhost mismatch.
    if os.path.exists("/.dockerenv"):
        try:
            import docker

            hostname = platform.node()
            me = docker.from_env().containers.get(hostname)
            nets = (me.attrs.get("NetworkSettings") or {}).get("Networks") or {}
            for name in nets:
                if name != "none":
                    return str(name)
        except Exception:
            return None
    return None


def _emit_event(
    db: Session,
    redis_client: Any,
    job: AnalysisJob,
    *,
    stage: str | None,
    progress_pct: int,
    message: str,
    level: str = "info",
) -> None:
    job.stage = stage
    job.progress_pct = progress_pct
    evt = JobEvent(
        job_id=job.id,
        stage=stage,
        level=level,
        progress_pct=progress_pct,
        message=message,
    )
    db.add(evt)
    db.commit()

    payload = json.dumps(
        {
            "id": evt.id,
            "job_id": str(job.id),
            "status": job.status,
            "stage": stage,
            "progress_pct": progress_pct,
            "level": level,
            "message": message,
            "created_at": evt.created_at.isoformat() if evt.created_at else _utcnow().isoformat(),
        }
    )
    if redis_client is not None:
        with contextlib.suppress(Exception):
            redis_client.publish(f"qc:job:{job.id}", payload)
    log.info("job_event", stage=stage, progress_pct=progress_pct, message=message)


def _check_cancel(db: Session, job_id: uuid.UUID) -> None:
    db.expire_all()
    row = db.execute(select(AnalysisJob.cancel_requested).where(AnalysisJob.id == job_id)).first()
    if row and row[0]:
        raise JobCancelledError("Analysis cancelled by user.")


def _save_plan(
    db: Session,
    job_id: uuid.UUID,
    kind: str,
    plan_obj: Any,
    *,
    candidate_id: uuid.UUID | None = None,
    findings_list: list[Any] | None = None,
) -> PlanSnapshot:
    snap = PlanSnapshot(
        job_id=job_id,
        candidate_id=candidate_id,
        kind=kind,
        plan_json=plan_obj.raw_json,
        total_cost=round(plan_obj.total_cost, 2),
        exec_ms=plan_obj.execution_time_ms,
    )
    db.add(snap)
    db.flush()
    for f in findings_list or []:
        db.add(
            PlanFinding(
                plan_id=snap.id,
                type=f.type,
                severity=f.severity,
                node_path=f.node_path,
                message=f.message,
                metrics_json=f.metrics,
            )
        )
    db.commit()
    return snap


def _enqueue_rq(job_id: str) -> str:
    settings = get_settings()
    r = redis.from_url(settings.redis_url)
    q = Queue(settings.rq_queue_name, connection=r)
    rq_job = q.enqueue(run_analysis_job, job_id, job_timeout=1800)
    return str(rq_job.id)


def enqueue_analysis_job(job_id: uuid.UUID) -> str:
    """Push an analysis job ID onto Redis/RQ as a trigger."""
    return _enqueue_rq(str(job_id))


def scrub_job_params(job: AnalysisJob) -> None:
    """Remove raw parameter literals from an AnalysisJob while preserving set count."""
    scrubbed_cfg = dict(job.config_json or {})
    raw_sets = scrubbed_cfg.pop("param_sets", None)
    if isinstance(raw_sets, list) and "param_set_count" not in scrubbed_cfg:
        scrubbed_cfg["param_set_count"] = len(raw_sets)
    job.param_values_json = None
    job.config_json = scrubbed_cfg


def run_analysis_job(job_id_str: str) -> None:
    """Execute the full six-stage QueryCoach pipeline for one analysis job."""
    settings = get_settings()
    job_id = uuid.UUID(job_id_str)
    session_factory = get_session_factory()
    redis_client = redis.from_url(settings.redis_url)
    sandbox: Sandbox | None = None
    timings: dict[str, float] = {}

    # Proactive leak cleanup on job start.
    try:
        reaped = reap_stale_sandboxes(settings.sandbox_max_age_min)
        if reaped:
            log.info("reaped_stale_sandboxes", count=len(reaped), containers=reaped)
    except Exception:
        pass

    with session_factory() as db:
        job = db.get(AnalysisJob, job_id)
        if job is None:
            log.error("job_not_found", job_id=job_id_str)
            return
        conn_row = db.get(Connection, job.connection_id)
        if conn_row is None:
            job.status = "failed"
            job.error = "Target connection no longer exists."
            job.finished_at = _utcnow()
            scrub_job_params(job)
            db.commit()
            return

        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            job_id=str(job.id),
            connection_id=str(conn_row.id),
        )

        if job.cancel_requested:
            job.status = "cancelled"
            job.finished_at = _utcnow()
            scrub_job_params(job)
            _emit_event(db, redis_client, job, stage=None, progress_pct=0, message="Cancelled.")
            return

        job.status = "running"
        job.started_at = _utcnow()
        job.error = None
        db.commit()

        cfg = dict(job.config_json or {})
        dataset_mode = str(cfg.get("dataset_mode", "full"))
        sample_pct = int(cfg.get("sample_pct", 20))
        runs = int(cfg.get("runs", settings.bench_runs))
        warmup = int(cfg.get("warmup", settings.bench_warmup))
        max_candidates = int(cfg.get("max_candidates", settings.max_candidates))
        shortlist_size = int(cfg.get("shortlist_size", settings.shortlist_size))
        write_benchmark = bool(cfg.get("write_benchmark", True))
        write_seconds = int(cfg.get("write_seconds", min(15, settings.write_bench_seconds)))
        write_clients = int(cfg.get("write_clients", min(4, settings.write_bench_clients)))
        write_reps = int(cfg.get("write_reps", 1))
        write_ratio = float(cfg.get("write_ratio", 0.2))
        hypo_min = float(cfg.get("hypo_min_improvement", settings.hypo_min_improvement))
        raw_params = job.param_values_json
        raw_param_sets = cfg.get("param_sets")
        param_sets: list[tuple[Any, ...]] | None = None
        if isinstance(raw_param_sets, list) and raw_param_sets:
            param_sets = [
                tuple(ps) for ps in raw_param_sets if isinstance(ps, (list, tuple)) and ps
            ]
        elif raw_params:
            param_sets = [tuple(raw_params)]
        params = param_sets[0] if param_sets else None

        try:
            password = CredentialBox(settings.secret_key).decrypt(conn_row.password_enc)
            target_dsn = _build_target_dsn(conn_row, password)

            # Query weight from collected stats (defaults to 1.0 for ad-hoc pasted queries).
            query_weight = 1.0
            if job.fingerprint_id is not None:
                fp_row = db.get(QueryFingerprint, job.fingerprint_id)
                if fp_row and fp_row.impact_pct > 0:
                    query_weight = max(0.05, fp_row.impact_pct / 100.0)

            _emit_event(
                db,
                redis_client,
                job,
                stage="collect",
                progress_pct=5,
                message=f"Connected to {conn_row.name} ({conn_row.host}:{conn_row.port}).",
            )

            with psycopg.connect(target_dsn) as target_conn:
                pg_version, pg_major = get_pg_version_info(target_conn)

                # Stage 2: Plan analysis
                t0 = time.perf_counter()
                _check_cancel(db, job.id)
                _emit_event(
                    db,
                    redis_client,
                    job,
                    stage="plan",
                    progress_pct=15,
                    message="Running EXPLAIN (FORMAT JSON) on target (read-only).",
                )
                base_features = extract(job.sql_text)
                tables = [t.name for t in base_features.tables]
                schema = fetch_table_columns(target_conn, tables)
                row_ests = fetch_table_row_estimates(target_conn, tables)
                features = extract(job.sql_text, schema=schema)
                col_stats = fetch_column_stats(target_conn, tables)
                existing_indexes = fetch_existing_indexes(target_conn, tables)

                baseline_plan = explain(
                    target_conn,
                    job.sql_text,
                    analyze=False,
                    params=params,
                    statement_timeout_ms=settings.statement_timeout_ms,
                )
                job.param_method = baseline_plan.param_method
                findings = analyze(baseline_plan, table_row_estimates=row_ests)
                _save_plan(db, job.id, "baseline", baseline_plan, findings_list=findings)
                timings["plan"] = round(time.perf_counter() - t0, 3)

                # Stage 3: Candidate generation & pruning
                t0 = time.perf_counter()
                _check_cancel(db, job.id)
                _emit_event(
                    db,
                    redis_client,
                    job,
                    stage="candidates",
                    progress_pct=28,
                    message=f"Extracting AST features across {len(tables)} table(s).",
                )
                batch = generate(
                    features,
                    stats=col_stats,
                    existing=existing_indexes,
                    max_columns=settings.max_index_columns,
                    max_candidates=max_candidates,
                )
                cand_db_map: dict[str, CandidateIndex] = {}
                for cand in batch.pruned:
                    db.add(
                        CandidateIndex(
                            job_id=job.id,
                            table_name=cand.table_name,
                            columns_json=[c.to_dict() for c in cand.columns],
                            ddl=cand.ddl,
                            origin_rule=cand.origin_rule,
                            status="pruned",
                            status_reason=cand.status_reason,
                        )
                    )
                for cand in batch.candidates:
                    row_c = CandidateIndex(
                        job_id=job.id,
                        table_name=cand.table_name,
                        columns_json=[c.to_dict() for c in cand.columns],
                        ddl=cand.ddl,
                        origin_rule=cand.origin_rule,
                        status="generated",
                    )
                    db.add(row_c)
                    db.flush()
                    cand_db_map[cand.index_name] = row_c
                db.commit()
                timings["candidates"] = round(time.perf_counter() - t0, 3)

                # Check if HypoPG is installed on target; if not, we screen inside sandbox.
                with target_conn.cursor() as cur:
                    cur.execute("SELECT 1 FROM pg_extension WHERE extname = 'hypopg'")
                    has_target_hypopg = cur.fetchone() is not None

                shortlist_hypo: list[HypoResultModel] = []
                all_hypo: list[HypoResultModel] = []
                if has_target_hypopg and batch.candidates:
                    t0 = time.perf_counter()
                    _check_cancel(db, job.id)
                    _emit_event(
                        db,
                        redis_client,
                        job,
                        stage="hypothetical",
                        progress_pct=42,
                        message=(
                            f"Screening {len(batch.candidates)} candidate(s) with HypoPG."
                        ),
                    )
                    shortlist_hypo, all_hypo, _ = hypo_evaluate(
                        target_conn,
                        job.sql_text,
                        batch.candidates,
                        params=params,
                        param_sets=param_sets,
                        table_row_estimates=row_ests,
                        min_improvement=hypo_min,
                        shortlist_size=shortlist_size,
                        statement_timeout_ms=settings.statement_timeout_ms,
                    )
                    for hr in all_hypo:
                        c_row = cand_db_map[hr.candidate.index_name]
                        c_row.status = hr.candidate.status
                        c_row.status_reason = hr.reason
                        db.add(
                            HypoResult(
                                candidate_id=c_row.id,
                                baseline_cost=hr.baseline_cost,
                                hypo_cost=hr.hypo_cost,
                                cost_reduction_pct=hr.cost_reduction_pct,
                                index_used=hr.index_used,
                                est_size_bytes=hr.est_size_bytes,
                            )
                        )
                        if hr.hypo_plan is not None:
                            _save_plan(
                                db,
                                job.id,
                                "hypothetical",
                                hr.hypo_plan,
                                candidate_id=c_row.id,
                            )
                    db.commit()
                    timings["hypothetical"] = round(time.perf_counter() - t0, 3)

            # Record reproducibility environment.
            sb_network = _detect_sandbox_network(settings.sandbox_network)
            db.add(
                Environment(
                    job_id=job.id,
                    pg_version=pg_version,
                    settings_json={
                        "statement_timeout_ms": settings.statement_timeout_ms,
                        "hypo_min_improvement": hypo_min,
                        "runs": runs,
                        "warmup": warmup,
                        "write_benchmark": write_benchmark,
                        "write_seconds": write_seconds,
                        "write_clients": write_clients,
                        "write_reps": write_reps,
                        "write_ratio": write_ratio,
                        "param_set_count": len(param_sets) if param_sets else 0,
                    },
                    dataset_mode=dataset_mode,
                    sample_pct=sample_pct if dataset_mode == "sampled" else None,
                    container_limits={
                        "cpus": settings.sandbox_cpus,
                        "memory": settings.sandbox_memory,
                        "image": settings.sandbox_image,
                    },
                    tool_versions={
                        "pg_major": pg_major,
                        "sqlglot": str(getattr(sqlglot, "__version__", "unknown")),
                        "python": platform.python_version(),
                    },
                    random_seed=settings.random_seed,
                )
            )
            db.commit()

            bench_results: list[BenchmarkResult] = []
            hypo_gains: dict[str, float] = {
                hr.candidate.index_name: hr.cost_reduction_pct for hr in all_hypo
            }

            if shortlist_hypo or (not has_target_hypopg and batch.candidates):
                # Stage 5a: Sandbox setup
                t0 = time.perf_counter()
                _check_cancel(db, job.id)
                _emit_event(
                    db,
                    redis_client,
                    job,
                    stage="sandbox_setup",
                    progress_pct=55,
                    message=(
                        f"Creating isolated sandbox ({dataset_mode} copy) "
                        f"using {settings.sandbox_image}."
                    ),
                )
                sb_opts = SandboxOptions(
                    image=settings.sandbox_image,
                    cpus=settings.sandbox_cpus,
                    memory=settings.sandbox_memory,
                    dataset_mode=dataset_mode,
                    sample_pct=sample_pct,
                    max_age_min=settings.sandbox_max_age_min,
                    random_seed=settings.random_seed,
                    job_id=str(job.id),
                    network_name=sb_network,
                )
                sandbox = create_sandbox(target_dsn, sb_opts)
                timings["sandbox_setup"] = round(time.perf_counter() - t0, 3)

                with psycopg.connect(sandbox.dsn) as sb_conn:
                    # Fallback: run HypoPG inside sandbox if target lacks HypoPG.
                    if not has_target_hypopg and batch.candidates:
                        _emit_event(
                            db,
                            redis_client,
                            job,
                            stage="hypothetical",
                            progress_pct=60,
                            message="Target lacks HypoPG; screening candidates inside sandbox.",
                        )
                        shortlist_hypo, all_hypo, _ = hypo_evaluate(
                            sb_conn,
                            job.sql_text,
                            batch.candidates,
                            params=params,
                            param_sets=param_sets,
                            table_row_estimates=row_ests,
                            min_improvement=hypo_min,
                            shortlist_size=shortlist_size,
                            statement_timeout_ms=settings.statement_timeout_ms,
                        )
                        for hr in all_hypo:
                            c_row = cand_db_map[hr.candidate.index_name]
                            c_row.status = hr.candidate.status
                            c_row.status_reason = hr.reason
                            hypo_gains[hr.candidate.index_name] = hr.cost_reduction_pct
                            db.add(
                                HypoResult(
                                    candidate_id=c_row.id,
                                    baseline_cost=hr.baseline_cost,
                                    hypo_cost=hr.hypo_cost,
                                    cost_reduction_pct=hr.cost_reduction_pct,
                                    index_used=hr.index_used,
                                    est_size_bytes=hr.est_size_bytes,
                                )
                            )
                        db.commit()

                    if shortlist_hypo:
                        # Stage 5b: Read baseline
                        t0 = time.perf_counter()
                        _check_cancel(db, job.id)
                        pset_note = (
                            f" across {len(param_sets)} parameter sets"
                            if param_sets and len(param_sets) > 1
                            else ""
                        )
                        _emit_event(
                            db,
                            redis_client,
                            job,
                            stage="benchmark_read",
                            progress_pct=65,
                            message=(
                                f"Measuring baseline read latency "
                                f"({runs} runs{pset_note}, warm cache)."
                            ),
                        )
                        p50_before, p95_before, base_runs = run_read_baseline(
                            sb_conn,
                            job.sql_text,
                            warmup_runs=warmup,
                            measured_runs=runs,
                            param_sets=param_sets,
                            statement_timeout_ms=settings.statement_timeout_ms,
                        )
                        for rec in base_runs:
                            db.add(
                                BenchmarkRun(
                                    job_id=job.id,
                                    candidate_id=None,
                                    kind=rec.kind,
                                    run_no=rec.run_no,
                                    value=rec.value,
                                    unit=rec.unit,
                                    param_json=rec.param_json,
                                    cache_mode=rec.cache_mode,
                                )
                            )
                        db.commit()

                        tps_cache: dict[str, float] = {}
                        write_elapsed = 0.0

                        def _timed_pgbench(script: str, clients: int, seconds: int) -> float:
                            nonlocal write_elapsed
                            tw = time.perf_counter()
                            try:
                                return sandbox.run_pgbench(script, clients, seconds)
                            finally:
                                write_elapsed += time.perf_counter() - tw

                        for idx, hr in enumerate(shortlist_hypo, start=1):
                            _check_cancel(db, job.id)
                            sb_cand: Candidate = hr.candidate
                            c_row = cand_db_map[sb_cand.index_name]
                            stage_label = "benchmark_write" if write_benchmark else "benchmark_read"
                            pct = 68 + int((idx / max(1, len(shortlist_hypo))) * 20)
                            _emit_event(
                                db,
                                redis_client,
                                job,
                                stage=stage_label,
                                progress_pct=pct,
                                message=(
                                    f"Benchmarking candidate {idx}/{len(shortlist_hypo)}: "
                                    f"{sb_cand.index_name}."
                                ),
                            )
                            b_res = run_candidate_benchmark(
                                sb_conn,
                                job.sql_text,
                                sb_cand,
                                p50_before_ms=p50_before,
                                p95_before_ms=p95_before,
                                warmup_runs=warmup,
                                measured_runs=runs,
                                param_sets=param_sets,
                                statement_timeout_ms=settings.statement_timeout_ms,
                                pgbench_runner=_timed_pgbench if write_benchmark else None,
                                tps_before_cache=tps_cache,
                                write_clients=write_clients,
                                write_seconds=write_seconds,
                                write_reps=write_reps,
                            )
                            bench_results.append(b_res)
                            c_row.status = "benchmarked"
                            c_row.status_reason = b_res.candidate.status_reason
                            for rr in b_res.raw_runs:
                                db.add(
                                    BenchmarkRun(
                                        job_id=job.id,
                                        candidate_id=(
                                            c_row.id if rr.candidate_index_name else None
                                        ),
                                        kind=rr.kind,
                                        run_no=rr.run_no,
                                        value=rr.value,
                                        unit=rr.unit,
                                        param_json=rr.param_json,
                                        cache_mode=rr.cache_mode,
                                    )
                                )
                            db.add(
                                BenchmarkSummary(
                                    candidate_id=c_row.id,
                                    p50_before_ms=b_res.p50_before_ms,
                                    p95_before_ms=b_res.p95_before_ms,
                                    p50_ms=b_res.p50_ms,
                                    p95_ms=b_res.p95_ms,
                                    mean_ms=b_res.mean_ms,
                                    stddev_ms=b_res.stddev_ms,
                                    index_used_actual=b_res.index_used_actual,
                                    index_size_bytes=b_res.index_size_bytes,
                                    table_size_bytes=b_res.table_size_bytes,
                                    build_ms=b_res.build_ms,
                                    tps_before=b_res.tps_before,
                                    tps_after=b_res.tps_after,
                                    write_overhead_pct=b_res.write_overhead_pct,
                                    cache_mode=b_res.cache_mode,
                                )
                            )
                            if b_res.actual_plan is not None:
                                _save_plan(
                                    db,
                                    job.id,
                                    "actual",
                                    b_res.actual_plan,
                                    candidate_id=c_row.id,
                                )
                            db.commit()
                        total_bench = round(time.perf_counter() - t0, 3)
                        timings["benchmark"] = total_bench
                        if write_benchmark and write_elapsed > 0:
                            timings["benchmark_write"] = round(write_elapsed, 3)
                            timings["benchmark_read"] = round(
                                max(0.0, total_bench - write_elapsed), 3
                            )
                        else:
                            timings["benchmark_read"] = total_bench

            # Stage 6: Score & recommend
            t0 = time.perf_counter()
            _check_cancel(db, job.id)
            _emit_event(
                db,
                redis_client,
                job,
                stage="score",
                progress_pct=92,
                message="Scoring benchmarked candidates and generating verdicts.",
            )
            baseline_has_sort = any(
                n.node_type == "Sort" for n in iter_nodes(baseline_plan.root)
            )
            recs = score(
                bench_results,
                query_weight=query_weight,
                write_ratio=write_ratio,
                weight_write=settings.score_weight_write,
                weight_storage=settings.score_weight_storage,
                hypo_gains=hypo_gains,
                baseline_has_sort=baseline_has_sort,
                table_row_estimates=row_ests,
            )
            for rec_item in recs:
                c_row = cand_db_map[rec_item.candidate.index_name]
                db.add(
                    Recommendation(
                        job_id=job.id,
                        candidate_id=c_row.id,
                        verdict=rec_item.verdict,
                        net_score=rec_item.net_score,
                        read_gain_pct=rec_item.read_gain_pct,
                        explanation=rec_item.explanation,
                        ddl=rec_item.ddl,
                        rollback_ddl=rec_item.rollback_ddl,
                        reason=rec_item.reason,
                    )
                )
            timings["score"] = round(time.perf_counter() - t0, 3)

            job.stage_timings_json = timings
            job.status = "succeeded"
            job.finished_at = _utcnow()
            _emit_event(
                db,
                redis_client,
                job,
                stage="cleanup",
                progress_pct=100,
                message=(
                    f"Completed with {len(recs)} benchmarked candidate(s)."
                    if recs
                    else "Completed: no candidate passed screening."
                ),
            )
        except JobCancelledError:
            job.status = "cancelled"
            job.finished_at = _utcnow()
            job.stage_timings_json = timings
            _emit_event(
                db,
                redis_client,
                job,
                stage="cleanup",
                progress_pct=job.progress_pct,
                message="Analysis cancelled by user.",
                level="warning",
            )
        except Exception as exc:
            log.exception("job_failed", error=str(exc))
            db.rollback()
            job = db.get(AnalysisJob, job_id)
            if job is not None:
                job.status = "failed"
                job.error = str(exc)
                job.stage_timings_json = timings
                job.finished_at = _utcnow()
                _emit_event(
                    db,
                    redis_client,
                    job,
                    stage="cleanup",
                    progress_pct=job.progress_pct,
                    message=f"Job failed: {exc}",
                    level="error",
                )
        finally:
            # Scrub raw parameter literals at rest once the job reaches a terminal state.
            try:
                final_job = db.get(AnalysisJob, job_id)
                if final_job is not None and final_job.status in {
                    "succeeded",
                    "failed",
                    "cancelled",
                }:
                    scrub_job_params(final_job)
                    db.commit()
            except Exception as exc:
                log.warning("param_scrub_failed", error=str(exc))
                db.rollback()
            if sandbox is not None:
                try:
                    sandbox.destroy()
                    log.info("sandbox_destroyed", container=sandbox.container_name)
                except Exception as exc:
                    log.warning("sandbox_destroy_failed", error=str(exc))
            structlog.contextvars.clear_contextvars()
