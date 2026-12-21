"""Unit tests for DB-facing engine modules using lightweight fake connections.

These tests keep CI's `pytest tests/unit --cov=app/engine --cov-fail-under=80` gate
fast and self-contained without requiring a live PostgreSQL instance.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.engine.collector import collect
from app.engine.hypo import evaluate
from app.engine.metadata import (
    fetch_column_stats,
    fetch_existing_indexes,
    fetch_table_columns,
    fetch_table_row_estimates,
)
from app.engine.models import Candidate, IndexColumnSpec
from app.engine.plans import explain
from app.engine.preflight import get_pg_version_info, run_preflight


class _FakeCursor:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self._result: Any = None

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def execute(self, sql: str, params: Any = None) -> None:
        self._result = self._handler(sql, params)

    def fetchone(self) -> Any:
        if isinstance(self._result, list):
            return self._result[0] if self._result else None
        return self._result

    def fetchall(self) -> list[Any]:
        if isinstance(self._result, list):
            return self._result
        return [] if self._result is None else [self._result]


class _FakeConn:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.rollbacks = 0
        self.executed: list[tuple[str, Any]] = []

    def _dispatch(self, sql: str, params: Any = None) -> Any:
        self.executed.append((sql, params))
        return self._handler(sql, params)

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self._dispatch)

    def rollback(self) -> None:
        self.rollbacks += 1


def _plan_payload(cost: float, index_name: str | None = None) -> dict[str, Any]:
    node: dict[str, Any] = {
        "Node Type": "Index Scan" if index_name else "Seq Scan",
        "Relation Name": "orders",
        "Startup Cost": 0.0,
        "Total Cost": cost,
        "Plan Rows": 10.0,
    }
    if index_name:
        node["Index Name"] = index_name
    return {"Plan": node}


def _cand(name: str, cols: tuple[str, ...]) -> Candidate:
    col_specs = tuple(IndexColumnSpec(c) for c in cols)
    cols_sql = ", ".join(cols)
    return Candidate(
        table_name="orders",
        columns=col_specs,
        origin_rule="single_equality",
        index_name=name,
        ddl=f"CREATE INDEX CONCURRENTLY {name} ON orders ({cols_sql})",
        rollback_ddl=f"DROP INDEX CONCURRENTLY {name}",
    )


def test_collector_groups_filters_and_ranks() -> None:
    def handler(sql: str, _params: Any) -> Any:
        if "information_schema.columns" in sql:
            return [("total_exec_time",)]
        if "SELECT current_user" in sql:
            return ("querycoach", "demo_ecommerce")
        return [
            (
                1,
                "SELECT * FROM orders WHERE customer_id = 1",
                10,
                80.0,
                8.0,
                12.0,
                20,
                50,
                5,
                "app",
            ),
            (
                2,
                "SELECT * FROM orders WHERE customer_id = 2",
                10,
                20.0,
                2.0,
                5.0,
                10,
                20,
                2,
                "app",
            ),
            (3, "SELECT * FROM products WHERE id = 1", 5, 50.0, 10.0, 10.0, 5, 10, 0, "app"),
            (4, "SET statement_timeout = '30s'", 100, 10.0, 0.1, 0.2, 0, 0, 0, "app"),
            (5, "SELECT * FROM orders", 5, 999.0, 199.8, 200.0, 5, 0, 0, "querycoach"),
            (6, "SELECT * FROM orders", 1, 999.0, 999.0, 999.0, 1, 0, 0, "ignored_role"),
        ]

    stats = collect(_FakeConn(handler), limit=10, exclude_roles=("ignored_role",))
    assert len(stats) == 2
    assert stats[0].calls == 20
    assert stats[0].total_ms == 100.0
    assert stats[0].impact_pct == pytest.approx(66.67, abs=0.01)
    assert stats[1].impact_pct == pytest.approx(33.33, abs=0.01)


def test_collector_legacy_columns_and_empty_rows() -> None:
    def handler(sql: str, _params: Any) -> Any:
        if "information_schema.columns" in sql:
            return [("total_time",)]
        if "SELECT current_user" in sql:
            return ("qc", "db")
        return []

    assert collect(_FakeConn(handler)) == []


def test_preflight_all_ok_and_warnings_and_errors() -> None:
    def ok_handler(sql: str, _params: Any) -> Any:
        if "SHOW server_version_num" in sql:
            return ("160004",)
        if "SHOW server_version" in sql:
            return ("16.4",)
        if "default_transaction_read_only" in sql:
            return ("on",)
        if "extname = 'pg_stat_statements'" in sql:
            return (1,)
        if "FROM pg_stat_statements" in sql:
            return (1,)
        if "pg_read_all_data" in sql:
            return (True,)
        if "extname = 'hypopg'" in sql:
            return (1,)
        return None

    report_ok = run_preflight(_FakeConn(ok_handler))
    assert report_ok.ready is True
    assert report_ok.pg_major == 16
    assert report_ok.read_only_enforced is True
    assert report_ok.pg_stat_statements_ready is True
    assert report_ok.hypopg_available is True

    def warn_handler(sql: str, _params: Any) -> Any:
        if "SHOW server_version_num" in sql:
            return ("130010",)
        if "SHOW server_version" in sql:
            return ("13.10",)
        if "default_transaction_read_only" in sql:
            return ("off",)
        if "extname = 'pg_stat_statements'" in sql:
            return None
        if "pg_read_all_data" in sql:
            return (False,)
        if "extname = 'hypopg'" in sql:
            return None
        return None

    report_warn = run_preflight(_FakeConn(warn_handler))
    assert report_warn.ready is True
    assert report_warn.read_only_enforced is False
    assert all(not c.passed for c in report_warn.checks)

    def err_handler(_sql: str, _params: Any) -> Any:
        raise RuntimeError("boom")

    report_err = run_preflight(_FakeConn(err_handler))
    assert report_err.ready is False
    assert any(c.severity == "error" for c in report_err.checks)
    assert get_pg_version_info(_FakeConn(ok_handler)) == ("16.4", 16)


def test_metadata_helpers() -> None:
    def handler(sql: str, _params: Any) -> Any:
        if "FROM pg_index ix" in sql:
            return [
                (
                    "idx_orders_c_d",
                    "Orders",
                    "btree",
                    False,
                    False,
                    2,
                    [1, 2],
                    [0, 1],
                    "CREATE INDEX ...",
                    ["customer_id", "created_at", None],
                )
            ]
        if "JOIN pg_attribute a" in sql:
            return [("Orders", "ID"), ("orders", "customer_id")]
        if "GREATEST(c.reltuples" in sql:
            return [("Orders", 50000)]
        if "FROM pg_stats" in sql:
            return [("Orders", "customer_id", -0.25, 0.01, 0.9)]
        return []

    conn = _FakeConn(handler)
    assert fetch_table_columns(conn, []) == {}
    assert fetch_table_columns(conn, ["orders"]) == {"orders": {"id", "customer_id"}}
    assert fetch_table_row_estimates(conn, []) == {}
    assert fetch_table_row_estimates(conn, ["orders"]) == {"orders": 50000}
    assert fetch_column_stats(conn, []) == {}
    stats = fetch_column_stats(conn, ["orders"])
    assert stats[("orders", "customer_id")].row_estimate == 50000
    assert fetch_existing_indexes(conn, []) == []
    idxs = fetch_existing_indexes(conn, ["orders"])
    assert idxs[0].directions == ("ASC", "DESC")
    assert idxs[0].columns == ("customer_id", "created_at")


def test_hypo_evaluate_multiparam_tiny_table_and_shortlist_cap() -> None:
    state = {"created": 0}

    def handler(sql: str, _params: Any) -> Any:
        if "hypopg_reset" in sql or "hypopg_drop_index" in sql or "SET LOCAL" in sql:
            return None
        if "hypopg_create_index" in sql:
            state["created"] += 1
            return (state["created"], f"hypo_{state['created']}")
        if "hypopg_relation_size" in sql:
            return (1_024_000,)
        if "EXPLAIN" in sql:
            if state["created"] == 0:
                return ([_plan_payload(1000.0)],)
            if state["created"] == 1:
                return ([_plan_payload(50.0, "hypo_1")],)
            if state["created"] == 2:
                return ([_plan_payload(200.0, "hypo_2")],)
            if state["created"] == 3:
                return ([_plan_payload(900.0, "hypo_3")],)
            return ([_plan_payload(1000.0, None)],)
        return None

    cands = [
        _cand("idx_1", ("customer_id",)),
        _cand("idx_2", ("created_at",)),
        _cand("idx_3", ("status",)),
        _cand("idx_4", ("notes",)),
    ]
    conn = _FakeConn(handler)
    shortlist, all_res, baseline = evaluate(
        conn,
        "SELECT * FROM orders WHERE customer_id = $1",
        cands,
        param_sets=[(1,), (2,)],
        shortlist_size=1,
    )
    assert baseline.total_cost == 1000.0
    assert len(shortlist) == 1
    assert shortlist[0].candidate.index_name == "idx_1"
    by_name = {r.candidate.index_name: r for r in all_res}
    assert "outside top 1" in (by_name["idx_2"].reason or "")
    assert "below" in (by_name["idx_3"].reason or "")
    assert "ignored" in (by_name["idx_4"].reason or "").lower()
    assert conn.rollbacks >= 2

    # Tiny-table threshold short-circuits reason before planner-ignored message.
    state["created"] = 0
    sl_tiny, res_tiny, _ = evaluate(
        _FakeConn(handler),
        "SELECT * FROM orders WHERE customer_id = 1",
        [_cand("idx_tiny", ("customer_id",))],
        table_row_estimates={"orders": 500},
    )
    assert sl_tiny == []
    assert "10,000" in (res_tiny[0].reason or "")


def test_explain_paths_generic_plan_params_and_sandbox() -> None:
    def make_handler(pg_num: str) -> Any:
        def handler(sql: str, _params: Any) -> Any:
            if "SHOW server_version_num" in sql:
                return (pg_num,)
            if "SHOW server_version" in sql:
                return ("16.4" if pg_num.startswith("16") else "15.4",)
            if "EXPLAIN" in sql:
                return ([_plan_payload(123.0)],)
            return None

        return handler

    # User-supplied params
    conn16 = _FakeConn(make_handler("160004"))
    p_param = explain(conn16, "SELECT * FROM orders WHERE id = $1", params=(1,))
    assert p_param.param_method == "user_supplied"
    assert p_param.total_cost == 123.0

    # PG 16+ GENERIC_PLAN when no params supplied
    p_gen = explain(conn16, "SELECT * FROM orders WHERE id = $1", analyze=False)
    assert p_gen.param_method == "generic_plan"

    # PG 15 without params raises ValueError
    conn15 = _FakeConn(make_handler("150004"))
    with pytest.raises(ValueError, match="positional parameters"):
        explain(conn15, "SELECT * FROM orders WHERE id = $1", analyze=False)

    # Sandbox allows write statement EXPLAIN ANALYZE with rollback
    p_sb = explain(conn16, "DELETE FROM orders WHERE id = 1", analyze=True, sandbox=True)
    assert p_sb.total_cost == 123.0
    assert conn16.rollbacks >= 1
