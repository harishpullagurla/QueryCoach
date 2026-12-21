"""Initial QueryCoach app-database schema.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-19 00:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_json = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "connections",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("host", sa.String(255), nullable=False),
        sa.Column("port", sa.Integer(), nullable=False),
        sa.Column("dbname", sa.String(128), nullable=False),
        sa.Column("username", sa.String(128), nullable=False),
        sa.Column("password_enc", sa.Text(), nullable=False),
        sa.Column("sslmode", sa.String(32), nullable=False),
        sa.Column("pg_version", sa.String(64), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("preflight_json", _json, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "query_fingerprints",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "connection_id",
            sa.Uuid(),
            sa.ForeignKey("connections.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("normalized_sql", sa.Text(), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("calls", sa.BigInteger(), nullable=False),
        sa.Column("total_ms", sa.Double(), nullable=False),
        sa.Column("mean_ms", sa.Double(), nullable=False),
        sa.Column("max_ms", sa.Double(), nullable=False),
        sa.Column("rows", sa.BigInteger(), nullable=False),
        sa.Column("shared_blks_hit", sa.BigInteger(), nullable=False),
        sa.Column("shared_blks_read", sa.BigInteger(), nullable=False),
        sa.Column("impact_pct", sa.Double(), nullable=False),
        sa.Column("collected_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("connection_id", "fingerprint", name="uq_conn_fingerprint"),
    )
    op.create_index("ix_query_fingerprints_connection_id", "query_fingerprints", ["connection_id"])
    op.create_index("ix_query_fingerprints_fingerprint", "query_fingerprints", ["fingerprint"])

    op.create_table(
        "analysis_jobs",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "connection_id",
            sa.Uuid(),
            sa.ForeignKey("connections.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "fingerprint_id",
            sa.Uuid(),
            sa.ForeignKey("query_fingerprints.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("sql_text", sa.Text(), nullable=False),
        sa.Column("param_values_json", _json, nullable=True),
        sa.Column("param_method", sa.String(32), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("stage", sa.String(32), nullable=True),
        sa.Column("progress_pct", sa.Integer(), nullable=False),
        sa.Column("config_json", _json, nullable=False),
        sa.Column("stage_timings_json", _json, nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("rq_job_id", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_analysis_jobs_connection_id", "analysis_jobs", ["connection_id"])
    op.create_index("ix_analysis_jobs_fingerprint_id", "analysis_jobs", ["fingerprint_id"])
    op.create_index("ix_analysis_jobs_status", "analysis_jobs", ["status"])

    op.create_table(
        "job_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column(
            "job_id",
            sa.Uuid(),
            sa.ForeignKey("analysis_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("stage", sa.String(32), nullable=True),
        sa.Column("level", sa.String(16), nullable=False),
        sa.Column("progress_pct", sa.Integer(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_job_events_job_id", "job_events", ["job_id"])

    op.create_table(
        "candidate_indexes",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "job_id",
            sa.Uuid(),
            sa.ForeignKey("analysis_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("table_name", sa.String(128), nullable=False),
        sa.Column("columns_json", _json, nullable=False),
        sa.Column("ddl", sa.Text(), nullable=False),
        sa.Column("origin_rule", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("status_reason", sa.Text(), nullable=True),
    )
    op.create_index("ix_candidate_indexes_job_id", "candidate_indexes", ["job_id"])

    op.create_table(
        "plan_snapshots",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "job_id",
            sa.Uuid(),
            sa.ForeignKey("analysis_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "candidate_id",
            sa.Uuid(),
            sa.ForeignKey("candidate_indexes.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("plan_json", _json, nullable=False),
        sa.Column("total_cost", sa.Double(), nullable=False),
        sa.Column("exec_ms", sa.Double(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_plan_snapshots_job_id", "plan_snapshots", ["job_id"])

    op.create_table(
        "plan_findings",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "plan_id",
            sa.Uuid(),
            sa.ForeignKey("plan_snapshots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("type", sa.String(64), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("node_path", sa.String(255), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("metrics_json", _json, nullable=False),
    )
    op.create_index("ix_plan_findings_plan_id", "plan_findings", ["plan_id"])

    op.create_table(
        "hypo_results",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "candidate_id",
            sa.Uuid(),
            sa.ForeignKey("candidate_indexes.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("baseline_cost", sa.Double(), nullable=False),
        sa.Column("hypo_cost", sa.Double(), nullable=False),
        sa.Column("cost_reduction_pct", sa.Double(), nullable=False),
        sa.Column("index_used", sa.Boolean(), nullable=False),
        sa.Column("est_size_bytes", sa.BigInteger(), nullable=True),
    )

    op.create_table(
        "benchmark_runs",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "job_id",
            sa.Uuid(),
            sa.ForeignKey("analysis_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "candidate_id",
            sa.Uuid(),
            sa.ForeignKey("candidate_indexes.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("run_no", sa.Integer(), nullable=False),
        sa.Column("value", sa.Double(), nullable=False),
        sa.Column("unit", sa.String(16), nullable=False),
        sa.Column("param_json", _json, nullable=True),
        sa.Column("cache_mode", sa.String(16), nullable=False),
    )
    op.create_index("ix_benchmark_runs_job_id", "benchmark_runs", ["job_id"])
    op.create_index("ix_benchmark_runs_candidate_id", "benchmark_runs", ["candidate_id"])

    op.create_table(
        "benchmark_summaries",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "candidate_id",
            sa.Uuid(),
            sa.ForeignKey("candidate_indexes.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("p50_before_ms", sa.Double(), nullable=False),
        sa.Column("p95_before_ms", sa.Double(), nullable=False),
        sa.Column("p50_ms", sa.Double(), nullable=False),
        sa.Column("p95_ms", sa.Double(), nullable=False),
        sa.Column("mean_ms", sa.Double(), nullable=False),
        sa.Column("stddev_ms", sa.Double(), nullable=False),
        sa.Column("index_used_actual", sa.Boolean(), nullable=False),
        sa.Column("index_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("table_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("build_ms", sa.Double(), nullable=False),
        sa.Column("tps_before", sa.Double(), nullable=True),
        sa.Column("tps_after", sa.Double(), nullable=True),
        sa.Column("write_overhead_pct", sa.Double(), nullable=True),
        sa.Column("cache_mode", sa.String(16), nullable=False),
    )

    op.create_table(
        "recommendations",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "job_id",
            sa.Uuid(),
            sa.ForeignKey("analysis_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "candidate_id",
            sa.Uuid(),
            sa.ForeignKey("candidate_indexes.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("verdict", sa.String(32), nullable=False),
        sa.Column("net_score", sa.Double(), nullable=False),
        sa.Column("read_gain_pct", sa.Double(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("ddl", sa.Text(), nullable=False),
        sa.Column("rollback_ddl", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
    )
    op.create_index("ix_recommendations_job_id", "recommendations", ["job_id"])

    op.create_table(
        "environments",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "job_id",
            sa.Uuid(),
            sa.ForeignKey("analysis_jobs.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("pg_version", sa.String(64), nullable=False),
        sa.Column("settings_json", _json, nullable=False),
        sa.Column("dataset_mode", sa.String(16), nullable=False),
        sa.Column("sample_pct", sa.Integer(), nullable=True),
        sa.Column("container_limits", _json, nullable=False),
        sa.Column("tool_versions", _json, nullable=False),
        sa.Column("random_seed", sa.Integer(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("environments")
    op.drop_table("recommendations")
    op.drop_table("benchmark_summaries")
    op.drop_table("benchmark_runs")
    op.drop_table("hypo_results")
    op.drop_table("plan_findings")
    op.drop_table("plan_snapshots")
    op.drop_table("candidate_indexes")
    op.drop_table("job_events")
    op.drop_table("analysis_jobs")
    op.drop_table("query_fingerprints")
    op.drop_table("connections")
