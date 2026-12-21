"""SQLAlchemy ORM models for QueryCoach's app database (docs section 6.1).

Includes the spec's 11 core tables plus targeted additions needed by FR/NFRs:
- query_fingerprints: shared_blks_hit, shared_blks_read (FR-03)
- analysis_jobs: sql_text, param_values_json, param_method, stage_timings_json,
  cancel_requested (ad-hoc queries, FR-05, NFR-06, RQ cooperative cancel)
- environments: random_seed (NFR-06)
- job_events: durable event log backing SSE replay
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Double,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Connection(Base):
    __tablename__ = "connections"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False, default=5432)
    dbname: Mapped[str] = mapped_column(String(128), nullable=False)
    username: Mapped[str] = mapped_column(String(128), nullable=False)
    password_enc: Mapped[str] = mapped_column(Text, nullable=False)
    sslmode: Mapped[str] = mapped_column(String(32), nullable=False, default="prefer")
    pg_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    preflight_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    fingerprints: Mapped[list[QueryFingerprint]] = relationship(
        back_populates="connection", cascade="all, delete-orphan"
    )
    jobs: Mapped[list[AnalysisJob]] = relationship(
        back_populates="connection", cascade="all, delete-orphan"
    )


class QueryFingerprint(Base):
    __tablename__ = "query_fingerprints"
    __table_args__ = (
        UniqueConstraint("connection_id", "fingerprint", name="uq_conn_fingerprint"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    connection_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    normalized_sql: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="pg_stat_statements")
    calls: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    total_ms: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    mean_ms: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    max_ms: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    rows: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    shared_blks_hit: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    shared_blks_read: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    impact_pct: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    connection: Mapped[Connection] = relationship(back_populates="fingerprints")
    jobs: Mapped[list[AnalysisJob]] = relationship(back_populates="fingerprint")


class AnalysisJob(Base):
    __tablename__ = "analysis_jobs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    connection_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    fingerprint_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("query_fingerprints.id", ondelete="SET NULL"), nullable=True, index=True
    )
    sql_text: Mapped[str] = mapped_column(Text, nullable=False)
    param_values_json: Mapped[list[Any] | None] = mapped_column(JSONType, nullable=True)
    param_method: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued", index=True)
    stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    progress_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    stage_timings_json: Mapped[dict[str, float]] = mapped_column(
        JSONType, nullable=False, default=dict
    )
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    rq_job_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    connection: Mapped[Connection] = relationship(back_populates="jobs")
    fingerprint: Mapped[QueryFingerprint | None] = relationship(back_populates="jobs")
    plans: Mapped[list[PlanSnapshot]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    candidates: Mapped[list[CandidateIndex]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    recommendations: Mapped[list[Recommendation]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    environment: Mapped[Environment | None] = relationship(
        back_populates="job", cascade="all, delete-orphan", uselist=False
    )
    events: Mapped[list[JobEvent]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class JobEvent(Base):
    __tablename__ = "job_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("analysis_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    level: Mapped[str] = mapped_column(String(16), nullable=False, default="info")
    progress_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    job: Mapped[AnalysisJob] = relationship(back_populates="events")


class PlanSnapshot(Base):
    __tablename__ = "plan_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("analysis_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("candidate_indexes.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)  # baseline|hypothetical|actual
    plan_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    total_cost: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    exec_ms: Mapped[float | None] = mapped_column(Double, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    job: Mapped[AnalysisJob] = relationship(back_populates="plans")
    findings: Mapped[list[PlanFinding]] = relationship(
        back_populates="plan", cascade="all, delete-orphan"
    )


class PlanFinding(Base):
    __tablename__ = "plan_findings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    plan_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("plan_snapshots.id", ondelete="CASCADE"), nullable=False, index=True
    )
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)  # info|warning|critical
    node_path: Mapped[str] = mapped_column(String(255), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)

    plan: Mapped[PlanSnapshot] = relationship(back_populates="findings")


class CandidateIndex(Base):
    __tablename__ = "candidate_indexes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("analysis_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    table_name: Mapped[str] = mapped_column(String(128), nullable=False)
    columns_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False)
    ddl: Mapped[str] = mapped_column(Text, nullable=False)
    origin_rule: Mapped[str] = mapped_column(String(64), nullable=False)
    # generated | screened_out | shortlisted | benchmarked | pruned
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="generated")
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    job: Mapped[AnalysisJob] = relationship(back_populates="candidates")
    hypo_result: Mapped[HypoResult | None] = relationship(
        back_populates="candidate", cascade="all, delete-orphan", uselist=False
    )
    benchmark_runs: Mapped[list[BenchmarkRun]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan"
    )
    benchmark_summary: Mapped[BenchmarkSummary | None] = relationship(
        back_populates="candidate", cascade="all, delete-orphan", uselist=False
    )
    recommendation: Mapped[Recommendation | None] = relationship(
        back_populates="candidate", cascade="all, delete-orphan", uselist=False
    )


class HypoResult(Base):
    __tablename__ = "hypo_results"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("candidate_indexes.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    baseline_cost: Mapped[float] = mapped_column(Double, nullable=False)
    hypo_cost: Mapped[float] = mapped_column(Double, nullable=False)
    cost_reduction_pct: Mapped[float] = mapped_column(Double, nullable=False)
    index_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    est_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    candidate: Mapped[CandidateIndex] = relationship(back_populates="hypo_result")


class BenchmarkRun(Base):
    __tablename__ = "benchmark_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("analysis_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("candidate_indexes.id", ondelete="CASCADE"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # read | write
    run_no: Mapped[int] = mapped_column(Integer, nullable=False)
    value: Mapped[float] = mapped_column(Double, nullable=False)
    unit: Mapped[str] = mapped_column(String(16), nullable=False)  # ms | tps
    param_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    cache_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="warm")

    candidate: Mapped[CandidateIndex | None] = relationship(back_populates="benchmark_runs")


class BenchmarkSummary(Base):
    __tablename__ = "benchmark_summaries"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("candidate_indexes.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    p50_before_ms: Mapped[float] = mapped_column(Double, nullable=False)
    p95_before_ms: Mapped[float] = mapped_column(Double, nullable=False)
    p50_ms: Mapped[float] = mapped_column(Double, nullable=False)
    p95_ms: Mapped[float] = mapped_column(Double, nullable=False)
    mean_ms: Mapped[float] = mapped_column(Double, nullable=False)
    stddev_ms: Mapped[float] = mapped_column(Double, nullable=False)
    index_used_actual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    index_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    table_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    build_ms: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    tps_before: Mapped[float | None] = mapped_column(Double, nullable=True)
    tps_after: Mapped[float | None] = mapped_column(Double, nullable=True)
    write_overhead_pct: Mapped[float | None] = mapped_column(Double, nullable=True)
    cache_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="warm")

    candidate: Mapped[CandidateIndex] = relationship(back_populates="benchmark_summary")


class Recommendation(Base):
    __tablename__ = "recommendations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("analysis_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("candidate_indexes.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    # recommended | optional | not_recommended | overlapping
    verdict: Mapped[str] = mapped_column(String(32), nullable=False)
    net_score: Mapped[float] = mapped_column(Double, nullable=False)
    read_gain_pct: Mapped[float] = mapped_column(Double, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    ddl: Mapped[str] = mapped_column(Text, nullable=False)
    rollback_ddl: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    job: Mapped[AnalysisJob] = relationship(back_populates="recommendations")
    candidate: Mapped[CandidateIndex] = relationship(back_populates="recommendation")


class Environment(Base):
    __tablename__ = "environments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("analysis_jobs.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    pg_version: Mapped[str] = mapped_column(String(64), nullable=False)
    settings_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    dataset_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="sampled")
    sample_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    container_limits: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    tool_versions: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    random_seed: Mapped[int] = mapped_column(Integer, nullable=False, default=42)

    job: Mapped[AnalysisJob] = relationship(back_populates="environment")
