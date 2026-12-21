"""Phase 4 unit tests for Markdown report rendering and API validation."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.api import analyses as analyses_api
from app.api.analyses import _redact_config
from app.db.models import AnalysisJob, Connection
from app.db.session import get_db
from app.engine.placeholders import max_placeholder_index as _max_placeholder_index
from app.engine.report import render_markdown
from app.jobs.runner import scrub_job_params
from app.main import app


def test_placeholder_validation_ignores_quoted_sql_and_comments() -> None:
    sql = (
        "SELECT '$8', \"column$9\", $$ $7 $$, $tag$ $6 $tag$, $1 "
        "-- $5\n/* $4 /* $3 */ */ WHERE id = E'escaped\\' $2' AND other_id = $10"
    )

    assert _max_placeholder_index(sql) == 10


def test_render_markdown_includes_ddl_numbers_and_disclaimer() -> None:
    md = render_markdown(
        job_id="11111111-1111-1111-1111-111111111111",
        sql_text="SELECT * FROM orders WHERE customer_id = 105 ORDER BY created_at DESC LIMIT 20",
        status="succeeded",
        findings=[
            {
                "type": "seq_scan_large_table",
                "severity": "critical",
                "node_path": "0.0.0",
                "message": "Read 100,000 rows to keep 5.",
            }
        ],
        recommendations=[
            {
                "verdict": "recommended",
                "net_score": 0.9566,
                "ddl": "CREATE INDEX CONCURRENTLY idx_orders_c ON orders (customer_id)",
                "rollback_ddl": "DROP INDEX CONCURRENTLY idx_orders_c",
                "read": {"p50_before_ms": 8.8, "p50_after_ms": 0.2, "reduction_pct": 97.3},
                "storage": {"index_size_mb": 3.2, "build_seconds": 0.09},
                "write": {"tps_before": 1200.0, "tps_after": 1185.0, "overhead_pct": 1.4},
                "explanation": "Cuts median latency by 97.3% for 3.2 MB.",
            }
        ],
        candidates=[
            {
                "table_name": "orders",
                "columns": [{"name": "customer_id"}],
                "status": "benchmarked",
                "status_reason": None,
                "hypo": {"cost_reduction_pct": 99.4, "est_size_bytes": 4_000_000},
                "benchmark": {"index_size_bytes": 3_399_680, "write_overhead_pct": 1.4},
                "recommendation": {"verdict": "recommended", "read_gain_pct": 97.3, "reason": None},
            }
        ],
        environment={
            "pg_version": "16.16",
            "dataset_mode": "full",
            "sample_pct": None,
            "container_limits": {"cpus": 2.0, "memory": "2g"},
            "random_seed": 42,
            "tool_versions": {"sqlglot": "30.41.0"},
        },
    )
    assert "CREATE INDEX CONCURRENTLY idx_orders_c" in md
    assert "DROP INDEX CONCURRENTLY idx_orders_c" in md
    assert "97.3%" in md
    assert "Illustrative of this workload" in md


def test_unsupported_report_format_returns_error_envelope() -> None:
    client = TestClient(app)
    res = client.get(f"/api/v1/analyses/{uuid.uuid4()}/report?format=pdf")
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "unsupported_format"


def test_redact_config_strips_param_sets_and_keeps_count() -> None:
    redacted = _redact_config(
        {
            "runs": 20,
            "write_ratio": 0.2,
            "param_sets": [[105, "secret@example.com"], [42, "other@example.com"]],
        }
    )
    assert "param_sets" not in redacted
    assert redacted["param_set_count"] == 2
    assert redacted["write_ratio"] == 0.2


def test_scrub_job_params_is_idempotent() -> None:
    job = AnalysisJob(
        connection_id=uuid.uuid4(),
        sql_text="SELECT * FROM orders WHERE customer_id = $1 AND email = $2",
        param_values_json=[105, "secret@example.com"],
        config_json={
            "runs": 20,
            "param_sets": [[105, "secret@example.com"], [42, "other@example.com"]],
        },
    )
    scrub_job_params(job)
    assert job.param_values_json is None
    assert "param_sets" not in job.config_json
    assert job.config_json["param_set_count"] == 2
    # Second call preserves param_set_count and remains scrubbed
    scrub_job_params(job)
    assert job.param_values_json is None
    assert job.config_json["param_set_count"] == 2


def _make_fake_db(store: dict[tuple[type, uuid.UUID], object]) -> MagicMock:
    db = MagicMock()
    db.get.side_effect = lambda model, pk: store.get((model, pk))

    def _add(obj: object) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()  # type: ignore[attr-defined]
        store[(type(obj), obj.id)] = obj  # type: ignore[attr-defined]

    db.add.side_effect = _add
    return db


def test_start_analysis_rejects_extra_and_unexpected_parameters() -> None:
    conn_id = uuid.uuid4()
    fake_conn = Connection(id=conn_id, name="Demo")
    fake_db = _make_fake_db({(Connection, conn_id): fake_conn})

    app.dependency_overrides[get_db] = lambda: fake_db
    try:
        client = TestClient(app)
        res_extra = client.post(
            "/api/v1/analyses",
            json={
                "connection_id": str(conn_id),
                "sql": "SELECT * FROM orders WHERE customer_id = $1 AND status = $2",
                "param_sets": [[105, "paid", "unexpected"]],
            },
        )
        assert res_extra.status_code == 400
        assert res_extra.json()["error"]["code"] == "extra_parameters"

        res_unexpected = client.post(
            "/api/v1/analyses",
            json={
                "connection_id": str(conn_id),
                "sql": "SELECT * FROM orders WHERE customer_id = 105",
                "params": [105],
            },
        )
        assert res_unexpected.status_code == 400
        assert res_unexpected.json()["error"]["code"] == "unexpected_parameters"
    finally:
        app.dependency_overrides.clear()


def test_start_analysis_enqueue_failure_scrubs_params(monkeypatch: object) -> None:
    conn_id = uuid.uuid4()
    store: dict[tuple[type, uuid.UUID], object] = {(Connection, conn_id): Connection(id=conn_id)}
    fake_db = _make_fake_db(store)

    def _boom(_job_id: uuid.UUID) -> str:
        raise RuntimeError("redis unavailable")

    monkeypatch.setattr(analyses_api, "enqueue_analysis_job", _boom)  # type: ignore[attr-defined]
    app.dependency_overrides[get_db] = lambda: fake_db
    try:
        client = TestClient(app)
        res = client.post(
            "/api/v1/analyses",
            json={
                "connection_id": str(conn_id),
                "sql": "SELECT * FROM orders WHERE customer_id = $1 AND status = $2",
                "param_sets": [[105, "secret@example.com"], [42, "other@example.com"]],
            },
        )
        assert res.status_code == 503
        assert res.json()["error"]["code"] == "queue_error"
    finally:
        app.dependency_overrides.clear()

    created_jobs = [v for (cls, _), v in store.items() if cls is AnalysisJob]
    assert len(created_jobs) == 1
    job = created_jobs[0]
    assert isinstance(job, AnalysisJob)
    assert job.status == "failed"
    assert job.finished_at is not None
    assert job.param_values_json is None
    assert "param_sets" not in job.config_json
    assert job.config_json["param_set_count"] == 2


def test_cancel_queued_analysis_scrubs_params() -> None:
    job_id = uuid.uuid4()
    job = AnalysisJob(
        id=job_id,
        connection_id=uuid.uuid4(),
        sql_text="SELECT * FROM orders WHERE customer_id = $1 AND status = $2",
        status="queued",
        param_values_json=[105, "secret@example.com"],
        config_json={
            "runs": 10,
            "param_sets": [[105, "secret@example.com"], [42, "other@example.com"]],
        },
    )
    fake_db = _make_fake_db({(AnalysisJob, job_id): job})

    app.dependency_overrides[get_db] = lambda: fake_db
    try:
        client = TestClient(app)
        res = client.post(f"/api/v1/analyses/{job_id}/cancel")
        assert res.status_code == 200
        assert res.json()["status"] == "cancelled"
    finally:
        app.dependency_overrides.clear()

    assert job.status == "cancelled"
    assert job.finished_at is not None
    assert job.param_values_json is None
    assert "param_sets" not in job.config_json
    assert job.config_json["param_set_count"] == 2
