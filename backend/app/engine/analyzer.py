"""Plain-language execution plan analyzer (FR-09, FR-10, docs section 5.2)."""

from __future__ import annotations

from app.engine.models import Finding, Plan, PlanNode
from app.engine.plans import iter_nodes

LARGE_TABLE_ROWS = 10_000
SEQ_SCAN_MIN_REMOVED_RATIO = 0.90
BAD_ESTIMATE_FACTOR = 10.0
COSTLY_LOOP_THRESHOLD = 1_000
SORT_SIGNIFICANT_TIME_SHARE_PCT = 15.0
HEAP_FETCH_MIN_COUNT = 100
HEAP_FETCH_MIN_RATIO = 0.10


def _share_pct(node: PlanNode, analyzed: bool) -> float:
    return node.time_share_pct if analyzed else node.cost_share_pct


def analyze(
    plan: Plan,
    *,
    table_row_estimates: dict[str, int] | None = None,
) -> list[Finding]:
    """Walk the plan tree and produce plain-language findings for expensive nodes."""
    findings: list[Finding] = []
    estimates = table_row_estimates or {}

    for node in iter_nodes(plan.root):
        share = _share_pct(node, plan.analyzed)

        # 1. Sequential scan on a large table
        if node.node_type == "Seq Scan" and node.filter:
            rel = node.relation or "table"
            if plan.analyzed and node.actual_rows is not None:
                removed = node.rows_removed_by_filter or 0.0
                rows_read = node.actual_rows + removed
                removed_ratio = (removed / rows_read) if rows_read > 0 else 0.0
                if rows_read > LARGE_TABLE_ROWS and removed_ratio > SEQ_SCAN_MIN_REMOVED_RATIO:
                    findings.append(
                        Finding(
                            type="seq_scan_large_table",
                            severity="critical" if share >= 40.0 else "warning",
                            node_path=node.node_path,
                            message=(
                                f"PostgreSQL read all {int(rows_read):,} rows in {rel} to keep "
                                f"{int(node.actual_rows):,} ({removed_ratio * 100:.1f}% "
                                "discarded). An index on the filter column could skip the rest."
                            ),
                            metrics={
                                "relation": rel,
                                "filter": node.filter,
                                "rows_read": int(rows_read),
                                "rows_kept": int(node.actual_rows),
                                "removed_pct": round(removed_ratio * 100.0, 2),
                                "time_share_pct": share,
                            },
                        )
                    )
            else:
                est_table_rows = estimates.get(rel, 0)
                if est_table_rows > LARGE_TABLE_ROWS:
                    findings.append(
                        Finding(
                            type="seq_scan_large_table",
                            severity="warning",
                            node_path=node.node_path,
                            message=(
                                f"Sequential scan on {rel} (~{est_table_rows:,} rows) with filter "
                                f"{node.filter}. An index on the filter column may avoid scanning "
                                "the full table."
                            ),
                            metrics={
                                "relation": rel,
                                "filter": node.filter,
                                "estimated_table_rows": est_table_rows,
                                "plan_rows": node.plan_rows,
                                "cost_share_pct": share,
                                "estimated": True,
                            },
                        )
                    )

        # 2. Explicit sort (significant time share or external merge)
        if node.node_type == "Sort":
            is_external = bool(
                node.sort_method and "external" in node.sort_method.lower()
            )
            is_significant = plan.analyzed and share >= SORT_SIGNIFICANT_TIME_SHARE_PCT
            sort_over_seq = (
                not plan.analyzed
                and any(n.node_type == "Seq Scan" for n in iter_nodes(node))
                and bool(node.sort_key)
            )
            if is_external or is_significant or sort_over_seq:
                sort_keys = ", ".join(node.sort_key) if node.sort_key else "sort columns"
                findings.append(
                    Finding(
                        type="explicit_sort",
                        severity="warning",
                        node_path=node.node_path,
                        message=(
                            f"Rows are sorted on ({sort_keys}) after being fetched. "
                            "An index in the same order avoids the sort."
                        ),
                        metrics={
                            "sort_key": list(node.sort_key),
                            "sort_method": node.sort_method,
                            "time_share_pct": share,
                            "estimated": not plan.analyzed,
                        },
                    )
                )

            # 3. Sort spilling to disk
            if node.sort_space_type and node.sort_space_type.lower() == "disk":
                findings.append(
                    Finding(
                        type="sort_disk_spill",
                        severity="critical",
                        node_path=node.node_path,
                        message="The sort did not fit in work_mem and spilled to disk.",
                        metrics={
                            "sort_method": node.sort_method,
                            "sort_space_type": node.sort_space_type,
                            "time_share_pct": share,
                        },
                    )
                )

        # 4. Bad row estimate (>10x off either way)
        if plan.analyzed and node.actual_rows is not None and node.plan_rows > 0:
            actual = node.actual_rows
            planned = node.plan_rows
            if actual > 0:
                ratio = actual / planned
                off_by = max(ratio, 1.0 / ratio)
            else:
                ratio = 0.0
                off_by = planned
            if off_by > BAD_ESTIMATE_FACTOR:
                findings.append(
                    Finding(
                        type="bad_row_estimate",
                        severity="warning",
                        node_path=node.node_path,
                        message=(
                            f"The planner estimated {int(planned):,} rows on {node.node_type} "
                            f"but actually saw {int(actual):,}; run ANALYZE or check "
                            "correlated columns."
                        ),
                        metrics={
                            "node_type": node.node_type,
                            "relation": node.relation,
                            "plan_rows": planned,
                            "actual_rows": actual,
                            "factor": round(off_by, 2),
                        },
                    )
                )

        # 5. Costly nested loop
        if node.node_type == "Nested Loop" and len(node.children) >= 2:
            inner = node.children[1]
            inner_loops = inner.actual_loops or 0.0
            inner_is_scan = inner.node_type in {
                "Seq Scan",
                "Index Scan",
                "Index Only Scan",
                "Bitmap Heap Scan",
            }
            if inner_loops > COSTLY_LOOP_THRESHOLD and inner_is_scan:
                is_seq = inner.node_type == "Seq Scan"
                if is_seq or share >= 20.0:
                    target = inner.relation or inner.node_type
                    findings.append(
                        Finding(
                            type="costly_nested_loop",
                            severity="critical" if is_seq else "warning",
                            node_path=node.node_path,
                            message=(
                                f"The join repeats the inner lookup on {target} "
                                f"{int(inner_loops):,} times ({inner.node_type}). "
                                "An index on the join key may help."
                            ),
                            metrics={
                                "inner_node_type": inner.node_type,
                                "inner_relation": inner.relation,
                                "inner_loops": int(inner_loops),
                                "time_share_pct": share,
                            },
                        )
                    )

        # 6. Hash join spill (Hash Batches > 1)
        if node.hash_batches is not None and node.hash_batches > 1:
            findings.append(
                Finding(
                    type="hash_join_spill",
                    severity="warning",
                    node_path=node.node_path,
                    message=(
                        f"The hash table did not fit in memory ({node.hash_batches} batches) "
                        "and spilled to disk."
                    ),
                    metrics={
                        "node_type": node.node_type,
                        "hash_batches": node.hash_batches,
                        "time_share_pct": share,
                    },
                )
            )

        # 7. High heap fetches on Index Only Scan
        if (
            node.node_type == "Index Only Scan"
            and node.heap_fetches is not None
            and node.actual_rows is not None
            and node.actual_rows > 0
        ):
            fetch_ratio = node.heap_fetches / node.actual_rows
            if (
                node.heap_fetches >= HEAP_FETCH_MIN_COUNT
                and fetch_ratio >= HEAP_FETCH_MIN_RATIO
            ):
                rel = node.relation or "the table"
                findings.append(
                    Finding(
                        type="heap_fetches",
                        severity="info",
                        node_path=node.node_path,
                        message=(
                            f"Index Only Scan on {rel} performed {int(node.heap_fetches):,} "
                            "heap fetches. The table needs VACUUM so index-only scans can "
                            "skip the heap."
                        ),
                        metrics={
                            "relation": node.relation,
                            "index_name": node.index_name,
                            "heap_fetches": int(node.heap_fetches),
                            "actual_rows": int(node.actual_rows),
                            "heap_fetch_pct": round(fetch_ratio * 100.0, 2),
                        },
                    )
                )

    return findings
