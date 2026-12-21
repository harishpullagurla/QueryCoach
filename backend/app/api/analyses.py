"""Analysis job lifecycle, SSE stream, plans, candidates, recommendations, and reports."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator, Sequence
from datetime import UTC, datetime
from typing import Any

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import PlainTextResponse, StreamingResponse
from sqlalchemy import asc, desc, select
from sqlalchemy.orm import Session

from app.api.schemas import AnalysisCreate, AnalysisStatusOut
from app.core.config import get_settings
from app.core.errors import AppError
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
from app.db.session import get_db, get_session_factory
from app.engine.placeholders import max_placeholder_index
from app.engine.report import render_markdown
from app.engine.safety import UnsafeSQLError, validate_read_only_select
from app.engine.scoring import recommendation_rank_key
from app.jobs.runner import enqueue_analysis_job, scrub_job_params

router = APIRouter(tags=["analyses"])

_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled"})


def _env_to_dict(env: Environment | None) -> dict[str, Any] | None:
    if env is None:
        return None
    return {
        "pg_version": env.pg_version,
        "settings": env.settings_json,
        "dataset_mode": env.dataset_mode,
        "sample_pct": env.sample_pct,
        "container_limits": env.container_limits,
        "tool_versions": env.tool_versions,
        "random_seed": env.random_seed,
    }


def _plan_has_sort(plan_json: dict[str, Any]) -> bool:
    def contains_sort(node: Any) -> bool:
        if not isinstance(node, dict):
            return False
        if node.get("Node Type") == "Sort":
            return True
        children = node.get("Plans", [])
        return isinstance(children, list) and any(contains_sort(child) for child in children)

    return contains_sort(plan_json.get("Plan", plan_json))


def _rank_recommendation_rows(
    db: Session, job_id: uuid.UUID, recs: Sequence[Recommendation]
) -> list[Recommendation]:
    if not recs:
        return []

    candidate_ids = {rec.candidate_id for rec in recs}
    candidates = {
        candidate.id: candidate
        for candidate in db.scalars(
            select(CandidateIndex).where(CandidateIndex.id.in_(candidate_ids))
        ).all()
    }
    baseline = db.scalar(
        select(PlanSnapshot).where(
            PlanSnapshot.job_id == job_id,
            PlanSnapshot.kind == "baseline",
        )
    )
    baseline_has_sort = _plan_has_sort(baseline.plan_json) if baseline else False
    best_single_score: dict[str, float] = {}
    for rec in recs:
        candidate = candidates.get(rec.candidate_id)
        if (
            candidate
            and len(candidate.columns_json) == 1
            and rec.verdict in {"recommended", "optional"}
        ):
            table = candidate.table_name.lower()
            best_single_score[table] = max(
                best_single_score.get(table, float("-inf")), rec.net_score
            )

    def rank_key(rec: Recommendation) -> tuple[int, float, int]:
        candidate = candidates.get(rec.candidate_id)
        sort_covering = bool(
            candidate
            and candidate.origin_rule in {"sort_aware_composite", "composite_eq_sort"}
            and len(candidate.columns_json) >= 2
        )
        comparison_score = (
            best_single_score.get(candidate.table_name.lower()) if candidate is not None else None
        )
        return recommendation_rank_key(
            rec.verdict,
            rec.net_score,
            sort_covering=sort_covering,
            baseline_has_sort=baseline_has_sort,
            comparison_score=comparison_score,
        )

    return sorted(recs, key=rank_key, reverse=True)


def _redact_config(config_json: dict[str, Any] | None) -> dict[str, Any]:
    """Strip raw parameter literals before returning job config over the API."""
    cfg = dict(config_json or {})
    raw_sets = cfg.pop("param_sets", None)
    if isinstance(raw_sets, list) and "param_set_count" not in cfg:
        cfg["param_set_count"] = len(raw_sets)
    return cfg


def _job_to_out(db: Session, job: AnalysisJob) -> AnalysisStatusOut:
    env = db.scalar(select(Environment).where(Environment.job_id == job.id))
    recs = db.scalars(
        select(Recommendation)
        .where(Recommendation.job_id == job.id)
    ).all()
    ranked_recs = _rank_recommendation_rows(db, job.id, recs)
    top_rec = ranked_recs[0] if ranked_recs else None
    return AnalysisStatusOut(
        id=job.id,
        connection_id=job.connection_id,
        fingerprint_id=job.fingerprint_id,
        sql_text=job.sql_text,
        param_method=job.param_method,
        status=job.status,
        stage=job.stage,
        progress_pct=job.progress_pct,
        config=_redact_config(job.config_json),
        stage_timings=job.stage_timings_json,
        error=job.error,
        environment=_env_to_dict(env),
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        top_verdict=top_rec.verdict if top_rec else None,
    )


def _serialize_candidates(db: Session, job_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(CandidateIndex).where(CandidateIndex.job_id == job_id)
    ).all()
    out: list[dict[str, Any]] = []
    for c in rows:
        hypo = db.scalar(select(HypoResult).where(HypoResult.candidate_id == c.id))
        summary = db.scalar(
            select(BenchmarkSummary).where(BenchmarkSummary.candidate_id == c.id)
        )
        rec = db.scalar(select(Recommendation).where(Recommendation.candidate_id == c.id))
        runs = db.scalars(
            select(BenchmarkRun)
            .where(BenchmarkRun.job_id == job_id, BenchmarkRun.candidate_id == c.id)
            .order_by(asc(BenchmarkRun.kind), asc(BenchmarkRun.run_no))
        ).all()
        out.append(
            {
                "id": str(c.id),
                "table_name": c.table_name,
                "columns": c.columns_json,
                "ddl": c.ddl,
                "origin_rule": c.origin_rule,
                "status": c.status,
                "status_reason": c.status_reason,
                "hypo": (
                    {
                        "baseline_cost": hypo.baseline_cost,
                        "hypo_cost": hypo.hypo_cost,
                        "cost_reduction_pct": hypo.cost_reduction_pct,
                        "index_used": hypo.index_used,
                        "est_size_bytes": hypo.est_size_bytes,
                    }
                    if hypo
                    else None
                ),
                "benchmark": (
                    {
                        "p50_before_ms": summary.p50_before_ms,
                        "p95_before_ms": summary.p95_before_ms,
                        "p50_ms": summary.p50_ms,
                        "p95_ms": summary.p95_ms,
                        "mean_ms": summary.mean_ms,
                        "stddev_ms": summary.stddev_ms,
                        "index_used_actual": summary.index_used_actual,
                        "index_size_bytes": summary.index_size_bytes,
                        "table_size_bytes": summary.table_size_bytes,
                        "build_ms": summary.build_ms,
                        "tps_before": summary.tps_before,
                        "tps_after": summary.tps_after,
                        "write_overhead_pct": summary.write_overhead_pct,
                        "cache_mode": summary.cache_mode,
                    }
                    if summary
                    else None
                ),
                "recommendation": (
                    {
                        "verdict": rec.verdict,
                        "net_score": rec.net_score,
                        "read_gain_pct": rec.read_gain_pct,
                        "explanation": rec.explanation,
                        "ddl": rec.ddl,
                        "rollback_ddl": rec.rollback_ddl,
                        "reason": rec.reason,
                    }
                    if rec
                    else None
                ),
                "runs": [
                    {
                        "kind": r.kind,
                        "run_no": r.run_no,
                        "value": r.value,
                        "unit": r.unit,
                        "param": (
                            {"redacted": True, "set_index": r.param_json.get("set_index")}
                            if isinstance(r.param_json, dict)
                            else None
                        ),
                        "cache_mode": r.cache_mode,
                    }
                    for r in runs
                ],
            }
        )
    return out


def _serialize_recommendations(db: Session, job_id: uuid.UUID) -> list[dict[str, Any]]:
    recs = db.scalars(
        select(Recommendation)
        .where(Recommendation.job_id == job_id)
        .order_by(desc(Recommendation.net_score))
    ).all()
    sorted_recs = _rank_recommendation_rows(db, job_id, recs)
    out: list[dict[str, Any]] = []
    for r in sorted_recs:
        s = db.scalar(
            select(BenchmarkSummary).where(BenchmarkSummary.candidate_id == r.candidate_id)
        )
        hypo = db.scalar(select(HypoResult).where(HypoResult.candidate_id == r.candidate_id))
        out.append(
            {
                "candidate_id": str(r.candidate_id),
                "verdict": r.verdict,
                "net_score": r.net_score,
                "ddl": r.ddl,
                "rollback_ddl": r.rollback_ddl,
                "read": {
                    "p50_before_ms": round(s.p50_before_ms, 2) if s else 0.0,
                    "p50_after_ms": round(s.p50_ms, 2) if s else 0.0,
                    "p95_before_ms": round(s.p95_before_ms, 2) if s else 0.0,
                    "p95_after_ms": round(s.p95_ms, 2) if s else 0.0,
                    "reduction_pct": round(r.read_gain_pct, 2),
                },
                "storage": {
                    "index_size_mb": round((s.index_size_bytes / (1024 * 1024)), 2) if s else 0.0,
                    "index_size_bytes": s.index_size_bytes if s else 0,
                    "build_seconds": round((s.build_ms / 1000.0), 2) if s else 0.0,
                },
                "write": {
                    "tps_before": s.tps_before if s else None,
                    "tps_after": s.tps_after if s else None,
                    "overhead_pct": s.write_overhead_pct if s else None,
                },
                "hypo_cost_reduction_pct": hypo.cost_reduction_pct if hypo else None,
                "cache_mode": s.cache_mode if s else "warm",
                "explanation": r.explanation,
                "reason": r.reason,
            }
        )
    return out


def _serialize_plans(db: Session, job_id: uuid.UUID) -> list[dict[str, Any]]:
    snaps = db.scalars(
        select(PlanSnapshot)
        .where(PlanSnapshot.job_id == job_id)
        .order_by(asc(PlanSnapshot.created_at))
    ).all()
    out: list[dict[str, Any]] = []
    for snap in snaps:
        findings = db.scalars(select(PlanFinding).where(PlanFinding.plan_id == snap.id)).all()
        out.append(
            {
                "id": str(snap.id),
                "candidate_id": str(snap.candidate_id) if snap.candidate_id else None,
                "kind": snap.kind,
                "total_cost": snap.total_cost,
                "exec_ms": snap.exec_ms,
                "plan_json": snap.plan_json,
                "findings": [
                    {
                        "id": str(f.id),
                        "type": f.type,
                        "severity": f.severity,
                        "node_path": f.node_path,
                        "message": f.message,
                        "metrics": f.metrics_json,
                    }
                    for f in findings
                ],
            }
        )
    return out


@router.post("/analyses", status_code=status.HTTP_202_ACCEPTED)
def start_analysis(
    payload: AnalysisCreate,
    db: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    conn_row = db.get(Connection, payload.connection_id)
    if conn_row is None:
        raise AppError("not_found", "Connection not found.", status_code=404)

    sql_text = (payload.sql or "").strip()
    fp_id = payload.fingerprint_id
    if not sql_text and fp_id is not None:
        fp = db.get(QueryFingerprint, fp_id)
        if fp is None:
            raise AppError("not_found", "Query fingerprint not found.", status_code=404)
        sql_text = fp.normalized_sql
    if not sql_text:
        raise AppError("missing_sql", "Provide either 'sql' or 'fingerprint_id'.")

    try:
        validate_read_only_select(sql_text)
    except UnsafeSQLError as exc:
        raise AppError("unsafe_sql", str(exc), status_code=400) from exc

    expected_params = max_placeholder_index(sql_text)
    provided_sets: list[list[Any]] = []
    if payload.param_sets:
        provided_sets = [list(ps) for ps in payload.param_sets if ps is not None]
    elif payload.params:
        provided_sets = [list(payload.params)]

    if expected_params == 0 and provided_sets:
        longest = max(len(ps) for ps in provided_sets)
        raise AppError(
            "unexpected_parameters",
            (
                "This query does not contain parameter placeholders ($1, $2, ...). "
                "Remove params/param_sets or add placeholders to the SQL."
            ),
            status_code=400,
            details={"expected_params": 0, "provided_params": longest},
        )

    if expected_params > 0 and (
        not provided_sets or any(len(ps) < expected_params for ps in provided_sets)
    ):
        shortest = min((len(ps) for ps in provided_sets), default=0)
        raise AppError(
            "missing_parameters",
            (
                f"This query contains parameter placeholder(s) ($1–${expected_params}). "
                "Provide representative values for every parameter set or replace them "
                "with literals before launching."
            ),
            status_code=400,
            details={"expected_params": expected_params, "provided_params": shortest},
        )

    if expected_params > 0 and any(len(ps) > expected_params for ps in provided_sets):
        longest = max(len(ps) for ps in provided_sets)
        raise AppError(
            "extra_parameters",
            (
                f"This query expects exactly {expected_params} parameter value(s) per set "
                f"($1–${expected_params}), but received {longest}."
            ),
            status_code=400,
            details={"expected_params": expected_params, "provided_params": longest},
        )

    config_payload = payload.options.model_dump()
    if provided_sets:
        config_payload["param_sets"] = provided_sets
        config_payload["param_set_count"] = len(provided_sets)
    param_method = (
        "user_multi"
        if len(provided_sets) > 1
        else "user_supplied"
        if len(provided_sets) == 1
        else "none"
    )

    job = AnalysisJob(
        connection_id=payload.connection_id,
        fingerprint_id=fp_id,
        sql_text=sql_text,
        param_values_json=provided_sets[0] if provided_sets else payload.params,
        param_method=param_method,
        status="queued",
        stage=None,
        progress_pct=0,
        config_json=config_payload,
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    try:
        rq_id = enqueue_analysis_job(job.id)
        job.rq_job_id = rq_id
        db.commit()
    except Exception as exc:
        job.status = "failed"
        job.error = f"Could not enqueue job: {exc}"
        job.finished_at = datetime.now(UTC)
        scrub_job_params(job)
        db.commit()
        raise AppError("queue_error", f"Could not enqueue job: {exc}", status_code=503) from exc

    return {
        "id": str(job.id),
        "status": job.status,
        "stage": job.stage,
        "progress_pct": job.progress_pct,
    }


@router.get("/analyses", response_model=list[AnalysisStatusOut])
def list_analyses(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),  # noqa: B008
) -> list[AnalysisStatusOut]:
    rows = db.scalars(
        select(AnalysisJob).order_by(desc(AnalysisJob.created_at)).limit(limit)
    ).all()
    return [_job_to_out(db, j) for j in rows]


@router.get("/analyses/{job_id}", response_model=AnalysisStatusOut)
def get_analysis(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),  # noqa: B008
) -> AnalysisStatusOut:
    job = db.get(AnalysisJob, job_id)
    if job is None:
        raise AppError("not_found", "Analysis job not found.", status_code=404)
    return _job_to_out(db, job)


@router.post("/analyses/{job_id}/cancel")
def cancel_analysis(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    job = db.get(AnalysisJob, job_id)
    if job is None:
        raise AppError("not_found", "Analysis job not found.", status_code=404)
    job.cancel_requested = True
    if job.status == "queued":
        job.status = "cancelled"
        job.finished_at = datetime.now(UTC)
        scrub_job_params(job)
    db.commit()
    return {"id": str(job.id), "status": job.status, "cancel_requested": True}


@router.get("/analyses/{job_id}/events")
async def stream_analysis_events(job_id: uuid.UUID) -> StreamingResponse:
    """Server-sent events stream replaying stored JobEvents and tailing Redis Pub/Sub."""
    settings = get_settings()
    session_factory = get_session_factory()

    with session_factory() as db:
        job = db.get(AnalysisJob, job_id)
        if job is None:
            raise AppError("not_found", "Analysis job not found.", status_code=404)
        initial_status = job.status
        past_events = [
            {
                "id": e.id,
                "job_id": str(e.job_id),
                "status": initial_status,
                "stage": e.stage,
                "progress_pct": e.progress_pct,
                "level": e.level,
                "message": e.message,
                "created_at": e.created_at.isoformat(),
            }
            for e in db.scalars(
                select(JobEvent).where(JobEvent.job_id == job_id).order_by(asc(JobEvent.id))
            ).all()
        ]

    async def _event_gen() -> AsyncGenerator[str, None]:
        for ev in past_events:
            yield f"data: {json.dumps(ev)}\n\n"

        if initial_status in _TERMINAL_STATUSES:
            yield f"event: done\ndata: {json.dumps({'status': initial_status})}\n\n"
            return

        r = aioredis.from_url(settings.redis_url)
        pubsub = r.pubsub()
        await pubsub.subscribe(f"qc:job:{job_id}")
        try:
            while True:
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=2.0)
                if msg is not None and msg.get("data"):
                    raw = msg["data"]
                    text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
                    yield f"data: {text}\n\n"
                    try:
                        parsed = json.loads(text)
                        if parsed.get("status") in _TERMINAL_STATUSES:
                            yield (
                                f"event: done\n"
                                f"data: {json.dumps({'status': parsed['status']})}\n\n"
                            )
                            return
                    except Exception:
                        pass
                else:
                    # Check DB status so clients exit cleanly if pubsub missed terminal event.
                    with session_factory() as check_db:
                        cur_status = check_db.scalar(
                            select(AnalysisJob.status).where(AnalysisJob.id == job_id)
                        )
                    if cur_status in _TERMINAL_STATUSES:
                        yield f"event: done\ndata: {json.dumps({'status': cur_status})}\n\n"
                        return
                    yield ": heartbeat\n\n"
                await asyncio.sleep(0.2)
        finally:
            await pubsub.unsubscribe(f"qc:job:{job_id}")
            await pubsub.close()
            await r.aclose()

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/analyses/{job_id}/plans")
def get_analysis_plans(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),  # noqa: B008
) -> list[dict[str, Any]]:
    if db.get(AnalysisJob, job_id) is None:
        raise AppError("not_found", "Analysis job not found.", status_code=404)
    return _serialize_plans(db, job_id)


@router.get("/analyses/{job_id}/candidates")
def get_analysis_candidates(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),  # noqa: B008
) -> list[dict[str, Any]]:
    if db.get(AnalysisJob, job_id) is None:
        raise AppError("not_found", "Analysis job not found.", status_code=404)
    return _serialize_candidates(db, job_id)


@router.get("/analyses/{job_id}/recommendations")
def get_analysis_recommendations(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),  # noqa: B008
) -> list[dict[str, Any]]:
    if db.get(AnalysisJob, job_id) is None:
        raise AppError("not_found", "Analysis job not found.", status_code=404)
    return _serialize_recommendations(db, job_id)


@router.get("/analyses/{job_id}/report")
def export_report(
    job_id: uuid.UUID,
    format: str = Query(default="md"),  # noqa: A002
    db: Session = Depends(get_db),  # noqa: B008
) -> PlainTextResponse:
    if format.lower() != "md":
        raise AppError(
            "unsupported_format",
            "MVP supports Markdown reports only (format=md).",
            status_code=400,
        )
    job = db.get(AnalysisJob, job_id)
    if job is None:
        raise AppError("not_found", "Analysis job not found.", status_code=404)

    plans = _serialize_plans(db, job_id)
    baseline_findings: list[dict[str, Any]] = []
    for p in plans:
        if p["kind"] == "baseline":
            baseline_findings = p["findings"]
            break

    env = db.scalar(select(Environment).where(Environment.job_id == job_id))
    md = render_markdown(
        job_id=str(job.id),
        sql_text=job.sql_text,
        status=job.status,
        findings=baseline_findings,
        recommendations=_serialize_recommendations(db, job_id),
        candidates=_serialize_candidates(db, job_id),
        environment=_env_to_dict(env),
    )
    return PlainTextResponse(
        content=md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="querycoach-{job.id}.md"'},
    )
