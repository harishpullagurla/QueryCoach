"""Target database connection, preflight, and query explorer routes (docs section 6.3)."""

from __future__ import annotations

import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import psycopg
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import asc, desc, func, or_, select
from sqlalchemy.orm import Session

from app.api.schemas import (
    CollectResponse,
    ConnectionCreate,
    ConnectionOut,
    QueryFingerprintOut,
)
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import CredentialBox
from app.db.models import Connection, PlanFinding, PlanSnapshot, QueryFingerprint
from app.db.session import get_db
from app.engine.collector import collect
from app.engine.preflight import run_preflight

router = APIRouter(tags=["connections"])


def _build_dsn(
    host: str, port: int, dbname: str, username: str, password: str, sslmode: str
) -> str:
    return (
        f"postgresql://{quote(username, safe='')}:{quote(password, safe='')}"
        f"@{host}:{port}/{quote(dbname, safe='')}?sslmode={sslmode}"
    )


def _to_connection_out(row: Connection) -> ConnectionOut:
    return ConnectionOut(
        id=row.id,
        name=row.name,
        host=row.host,
        port=row.port,
        dbname=row.dbname,
        username=row.username,
        sslmode=row.sslmode,
        pg_version=row.pg_version,
        status=row.status,
        preflight=row.preflight_json,
        created_at=row.created_at,
    )


def _to_fp_out(row: QueryFingerprint) -> QueryFingerprintOut:
    return QueryFingerprintOut(
        id=row.id,
        connection_id=row.connection_id,
        fingerprint=row.fingerprint,
        normalized_sql=row.normalized_sql,
        source=row.source,
        calls=row.calls,
        total_ms=row.total_ms,
        mean_ms=row.mean_ms,
        max_ms=row.max_ms,
        rows=row.rows,
        shared_blks_hit=row.shared_blks_hit,
        shared_blks_read=row.shared_blks_read,
        impact_pct=row.impact_pct,
        collected_at=row.collected_at,
    )


@router.post("/connections", response_model=ConnectionOut, status_code=status.HTTP_201_CREATED)
def create_connection(
    payload: ConnectionCreate,
    db: Session = Depends(get_db),  # noqa: B008
) -> ConnectionOut:
    settings = get_settings()
    try:
        box = CredentialBox(settings.secret_key)
    except Exception as exc:
        raise AppError("config_error", str(exc), status_code=500) from exc

    dsn = _build_dsn(
        payload.host,
        payload.port,
        payload.dbname,
        payload.username,
        payload.password,
        payload.sslmode,
    )
    try:
        with psycopg.connect(dsn, connect_timeout=8) as target_conn:
            report = run_preflight(target_conn)
    except Exception as exc:
        raise AppError(
            "connection_failed",
            f"Could not connect to target database: {exc}",
            status_code=status.HTTP_400_BAD_REQUEST,
        ) from exc

    row = Connection(
        name=payload.name.strip(),
        host=payload.host.strip(),
        port=payload.port,
        dbname=payload.dbname.strip(),
        username=payload.username.strip(),
        password_enc=box.encrypt(payload.password),
        sslmode=payload.sslmode,
        pg_version=report.pg_version,
        status="ready" if report.ready else "error",
        preflight_json=asdict(report),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _to_connection_out(row)


@router.get("/connections", response_model=list[ConnectionOut])
def list_connections(db: Session = Depends(get_db)) -> list[ConnectionOut]:  # noqa: B008
    rows = db.scalars(select(Connection).order_by(desc(Connection.created_at))).all()
    return [_to_connection_out(r) for r in rows]


@router.post("/connections/{connection_id}/preflight", response_model=ConnectionOut)
def rerun_preflight(
    connection_id: uuid.UUID,
    db: Session = Depends(get_db),  # noqa: B008
) -> ConnectionOut:
    row = db.get(Connection, connection_id)
    if row is None:
        raise AppError("not_found", "Connection not found.", status_code=404)

    settings = get_settings()
    password = CredentialBox(settings.secret_key).decrypt(row.password_enc)
    dsn = _build_dsn(row.host, row.port, row.dbname, row.username, password, row.sslmode)
    try:
        with psycopg.connect(dsn, connect_timeout=8) as target_conn:
            report = run_preflight(target_conn)
    except Exception as exc:
        raise AppError("connection_failed", f"Preflight failed: {exc}", status_code=400) from exc

    row.pg_version = report.pg_version
    row.status = "ready" if report.ready else "error"
    row.preflight_json = asdict(report)
    db.commit()
    db.refresh(row)
    return _to_connection_out(row)


@router.delete("/connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_connection(
    connection_id: uuid.UUID,
    db: Session = Depends(get_db),  # noqa: B008
) -> None:
    row = db.get(Connection, connection_id)
    if row is None:
        raise AppError("not_found", "Connection not found.", status_code=404)
    db.delete(row)
    db.commit()


@router.post("/connections/{connection_id}/collect", response_model=CollectResponse)
def collect_queries(
    connection_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),  # noqa: B008
) -> CollectResponse:
    row = db.get(Connection, connection_id)
    if row is None:
        raise AppError("not_found", "Connection not found.", status_code=404)

    settings = get_settings()
    password = CredentialBox(settings.secret_key).decrypt(row.password_enc)
    dsn = _build_dsn(row.host, row.port, row.dbname, row.username, password, row.sslmode)
    try:
        with psycopg.connect(dsn, connect_timeout=8) as target_conn:
            stats = collect(target_conn, limit=limit)
    except Exception as exc:
        raise AppError(
            "collect_failed",
            f"Could not read pg_stat_statements: {exc}",
            status_code=400,
        ) from exc

    now = datetime.now(UTC)
    existing = {
        fp.fingerprint: fp
        for fp in db.scalars(
            select(QueryFingerprint).where(QueryFingerprint.connection_id == connection_id)
        ).all()
    }
    for s in stats:
        fp = existing.get(s.fingerprint)
        if fp is None:
            db.add(
                QueryFingerprint(
                    connection_id=connection_id,
                    fingerprint=s.fingerprint,
                    normalized_sql=s.normalized_sql,
                    source=s.source,
                    calls=s.calls,
                    total_ms=s.total_ms,
                    mean_ms=s.mean_ms,
                    max_ms=s.max_ms,
                    rows=s.rows,
                    shared_blks_hit=s.shared_blks_hit,
                    shared_blks_read=s.shared_blks_read,
                    impact_pct=s.impact_pct,
                    collected_at=now,
                )
            )
        else:
            fp.normalized_sql = s.normalized_sql
            fp.calls = s.calls
            fp.total_ms = s.total_ms
            fp.mean_ms = s.mean_ms
            fp.max_ms = s.max_ms
            fp.rows = s.rows
            fp.shared_blks_hit = s.shared_blks_hit
            fp.shared_blks_read = s.shared_blks_read
            fp.impact_pct = s.impact_pct
            fp.collected_at = now
    db.commit()
    return CollectResponse(collected=len(stats), connection_id=connection_id)


@router.get("/connections/{connection_id}/queries")
def list_queries(
    connection_id: uuid.UUID,
    search: str | None = Query(default=None),
    sort: str = Query(default="impact_pct", pattern="^(impact_pct|total_ms|mean_ms|calls)$"),
    order: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    stmt = select(QueryFingerprint).where(QueryFingerprint.connection_id == connection_id)
    if search:
        like_term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                QueryFingerprint.normalized_sql.ilike(like_term),
                QueryFingerprint.fingerprint.ilike(like_term),
            )
        )

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    sort_col = getattr(QueryFingerprint, sort)
    stmt = stmt.order_by(desc(sort_col) if order == "desc" else asc(sort_col))
    rows = db.scalars(stmt.limit(limit).offset(offset)).all()
    next_cursor = str(offset + limit) if offset + limit < total else None
    return {
        "items": [_to_fp_out(r).model_dump(mode="json") for r in rows],
        "total": int(total),
        "limit": limit,
        "offset": offset,
        "next_cursor": next_cursor,
    }


@router.get("/queries/{query_id}")
def get_query_detail(
    query_id: uuid.UUID,
    db: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    fp = db.get(QueryFingerprint, query_id)
    if fp is None:
        raise AppError("not_found", "Query fingerprint not found.", status_code=404)

    latest_plan = db.scalars(
        select(PlanSnapshot)
        .join(PlanSnapshot.job)
        .where(
            PlanSnapshot.kind == "baseline",
            PlanSnapshot.job.has(fingerprint_id=query_id),
        )
        .order_by(desc(PlanSnapshot.created_at))
        .limit(1)
    ).first()

    plan_payload: dict[str, Any] | None = None
    if latest_plan is not None:
        findings = db.scalars(
            select(PlanFinding).where(PlanFinding.plan_id == latest_plan.id)
        ).all()
        plan_payload = {
            "id": str(latest_plan.id),
            "kind": latest_plan.kind,
            "total_cost": latest_plan.total_cost,
            "exec_ms": latest_plan.exec_ms,
            "plan_json": latest_plan.plan_json,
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

    return {
        "query": _to_fp_out(fp).model_dump(mode="json"),
        "latest_plan": plan_payload,
    }
