"""EXPLAIN (FORMAT JSON) runner and recursive plan tree parser (FR-08, docs section 5.2)."""

from __future__ import annotations

import json
from typing import Any

from app.engine.models import Plan, PlanNode
from app.engine.placeholders import bind_positional_params, has_placeholders
from app.engine.preflight import get_pg_version_info
from app.engine.safety import parse_single_statement, validate_read_only_select


def _parse_node(raw: dict[str, Any], path: str) -> PlanNode:
    sort_key_raw = raw.get("Sort Key")
    sort_key = tuple(str(k) for k in sort_key_raw) if isinstance(sort_key_raw, list) else ()

    children_raw = raw.get("Plans") or []
    children = [_parse_node(child, f"{path}.{idx}") for idx, child in enumerate(children_raw)]

    def _opt_float(key: str) -> float | None:
        val = raw.get(key)
        return float(val) if val is not None else None

    def _opt_int(key: str) -> int | None:
        val = raw.get(key)
        return int(val) if val is not None else None

    return PlanNode(
        node_path=path,
        node_type=str(raw.get("Node Type", "Unknown")),
        relation=str(raw["Relation Name"]) if raw.get("Relation Name") else None,
        alias=str(raw["Alias"]) if raw.get("Alias") else None,
        schema_name=str(raw["Schema"]) if raw.get("Schema") else None,
        filter=str(raw["Filter"]) if raw.get("Filter") else None,
        index_name=str(raw["Index Name"]) if raw.get("Index Name") else None,
        index_cond=str(raw["Index Cond"]) if raw.get("Index Cond") else None,
        recheck_cond=str(raw["Recheck Cond"]) if raw.get("Recheck Cond") else None,
        sort_key=sort_key,
        sort_method=str(raw["Sort Method"]) if raw.get("Sort Method") else None,
        sort_space_type=str(raw["Sort Space Type"]) if raw.get("Sort Space Type") else None,
        hash_batches=_opt_int("Hash Batches"),
        startup_cost=float(raw.get("Startup Cost", 0.0)),
        total_cost=float(raw.get("Total Cost", 0.0)),
        plan_rows=float(raw.get("Plan Rows", 0.0)),
        actual_rows=_opt_float("Actual Rows"),
        actual_loops=_opt_float("Actual Loops"),
        actual_startup_time_ms=_opt_float("Actual Startup Time"),
        actual_total_time_ms=_opt_float("Actual Total Time"),
        rows_removed_by_filter=_opt_float("Rows Removed by Filter"),
        heap_fetches=_opt_float("Heap Fetches"),
        shared_hit_blocks=int(raw.get("Shared Hit Blocks", 0)),
        shared_read_blocks=int(raw.get("Shared Read Blocks", 0)),
        children=children,
    )


def _compute_shares(node: PlanNode, root_time_ms: float | None, root_cost: float) -> None:
    """Compute exclusive time share (for analyzed plans) and cost share per node."""
    if root_time_ms is not None and node.actual_total_time_ms is not None:
        node_inclusive = node.actual_total_time_ms * (node.actual_loops or 1.0)
        child_inclusive = sum(
            (c.actual_total_time_ms or 0.0) * (c.actual_loops or 1.0)
            for c in node.children
            if c.actual_total_time_ms is not None
        )
        exclusive = max(0.0, node_inclusive - child_inclusive)
        node.exclusive_time_ms = round(exclusive, 4)
        node.time_share_pct = (
            round(min(100.0, (exclusive / root_time_ms) * 100.0), 2) if root_time_ms > 0 else 0.0
        )

    child_cost = sum(c.total_cost for c in node.children)
    excl_cost = max(0.0, node.total_cost - child_cost)
    node.cost_share_pct = (
        round(min(100.0, (excl_cost / root_cost) * 100.0), 2) if root_cost > 0 else 0.0
    )

    for child in node.children:
        _compute_shares(child, root_time_ms, root_cost)


def iter_nodes(node: PlanNode) -> list[PlanNode]:
    """Flatten a PlanNode tree in pre-order traversal."""
    out = [node]
    for child in node.children:
        out.extend(iter_nodes(child))
    return out


def from_explain_json(
    payload: dict[str, Any] | list[dict[str, Any]],
    *,
    sql: str = "",
    param_method: str = "none",
) -> Plan:
    """Parse raw PostgreSQL EXPLAIN (FORMAT JSON) output into a Plan dataclass."""
    top = payload[0] if isinstance(payload, list) else payload
    raw_plan = top["Plan"]
    root = _parse_node(raw_plan, "0")
    analyzed = root.actual_total_time_ms is not None
    exec_time = float(top["Execution Time"]) if top.get("Execution Time") is not None else None
    planning_time = float(top["Planning Time"]) if top.get("Planning Time") is not None else None

    root_time_ms: float | None = None
    if analyzed:
        root_time_ms = exec_time if exec_time is not None else root.actual_total_time_ms
        if root_time_ms is not None and root_time_ms <= 0:
            root_time_ms = root.actual_total_time_ms

    _compute_shares(root, root_time_ms, root.total_cost)

    return Plan(
        sql=sql,
        root=root,
        raw_json=top,
        total_cost=root.total_cost,
        analyzed=analyzed,
        param_method=param_method,
        planning_time_ms=planning_time,
        execution_time_ms=exec_time,
    )


def explain(
    conn: Any,
    sql: str,
    *,
    analyze: bool = False,
    buffers: bool = True,
    params: tuple[Any, ...] | list[Any] | None = None,
    statement_timeout_ms: int = 30_000,
    sandbox: bool = False,
) -> Plan:
    """Safely run EXPLAIN (FORMAT JSON) on PostgreSQL and return a parsed Plan.

    Safety rules (FR-08, NFR-01, NFR-03):
    - On target connections (sandbox=False), only single read-only SELECTs are allowed.
    - Inside the sandbox (sandbox=True), write statements may run with EXPLAIN ANALYZE
      only inside a transaction that is unconditionally rolled back.
    """
    cleaned_sql = sql.strip().rstrip(";")
    if not sandbox:
        validate_read_only_select(cleaned_sql)
    else:
        parse_single_statement(cleaned_sql)

    options = ["FORMAT JSON"]
    if analyze:
        options.insert(0, "ANALYZE")
        if buffers:
            options.insert(1, "BUFFERS")

    param_method = "none"
    use_generic_plan = False
    if params is not None and len(params) > 0:
        param_method = "user_supplied"
    elif has_placeholders(cleaned_sql):
        _, pg_major = get_pg_version_info(conn)
        if not analyze and pg_major >= 16:
            options.insert(0, "GENERIC_PLAN")
            param_method = "generic_plan"
            use_generic_plan = True
        else:
            raise ValueError(
                "Query contains positional parameters ($1, ...) without parameter values. "
                "Provide parameter values (GENERIC_PLAN requires PostgreSQL 16+ and "
                "analyze=False)."
            )

    explain_sql = f"EXPLAIN ({', '.join(options)}) {cleaned_sql}"
    timeout_int = max(100, int(statement_timeout_ms))

    # psycopg uses %s placeholders while PostgreSQL normalized queries use $1, $2...
    exec_sql = explain_sql
    exec_params: tuple[Any, ...] | None = None
    if params and not use_generic_plan:
        exec_sql, exec_params = bind_positional_params(explain_sql, params)

    try:
        with conn.cursor() as cur:
            cur.execute(f"SET LOCAL statement_timeout = '{timeout_int}ms'")
            if exec_params is not None:
                cur.execute(exec_sql, exec_params)
            else:
                cur.execute(exec_sql)
            row = cur.fetchone()
    finally:
        # Always rollback so SET LOCAL and any sandbox write EXPLAIN ANALYZE leave zero state.
        conn.rollback()

    if not row:
        raise RuntimeError("EXPLAIN returned no output.")

    raw_payload = row[0]
    if isinstance(raw_payload, str):
        raw_payload = json.loads(raw_payload)

    return from_explain_json(raw_payload, sql=cleaned_sql, param_method=param_method)
