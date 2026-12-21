"""HypoPG hypothetical index screening evaluator (FR-15, FR-16, docs section 5.4).

IMPORTANT: HypoPG virtual indexes live in private backend memory for the creating
PostgreSQL session. Always pass a single pinned connection (never a pool checkout
per call) to evaluate().
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.engine.models import Candidate, HypoResult, Plan
from app.engine.plans import explain, iter_nodes


def _build_hypo_create_sql(candidate: Candidate) -> str:
    cols_sql = ", ".join(c.to_sql() for c in candidate.columns)
    return f"CREATE INDEX ON {candidate.table_name} ({cols_sql})"


def _plan_uses_index(plan: Plan, index_name: str) -> bool:
    """Return True if any plan node references the exact HypoPG virtual index name."""
    target = index_name.lower()
    for node in iter_nodes(plan.root):
        if node.index_name and node.index_name.lower() == target:
            return True
    return False


def evaluate(
    conn: Any,
    sql: str,
    candidates: list[Candidate] | tuple[Candidate, ...],
    *,
    params: tuple[Any, ...] | list[Any] | None = None,
    param_sets: Sequence[tuple[Any, ...] | list[Any]] | None = None,
    table_row_estimates: dict[str, int] | None = None,
    min_improvement: float = 0.20,
    shortlist_size: int = 3,
    statement_timeout_ms: int = 30_000,
) -> tuple[list[HypoResult], list[HypoResult], Plan]:
    """Screen candidates using HypoPG on a single pinned PostgreSQL connection.

    Evaluates across all supplied parameter sets so skew-sensitive indexes are not
    discarded solely because Set 1 chooses a different plan. Also enforces the
    10,000-row tiny-table threshold with a clear screening reason.

    Returns (shortlist, all_results, baseline_plan).
    Always calls hypopg_reset() on entry and exit so zero virtual indexes leak (NFR-11).
    """
    with conn.cursor() as cur:
        cur.execute("SELECT hypopg_reset()")
    conn.rollback()

    effective_sets: list[tuple[Any, ...] | list[Any] | None]
    if param_sets:
        effective_sets = list(param_sets)
    elif params is not None:
        effective_sets = [params]
    else:
        effective_sets = [None]

    row_est_map = {k.lower(): v for k, v in (table_row_estimates or {}).items()}

    baseline_plans = [
        explain(
            conn,
            sql,
            analyze=False,
            params=pset,
            statement_timeout_ms=statement_timeout_ms,
        )
        for pset in effective_sets
    ]
    baseline_plan = baseline_plans[0]
    baseline_cost = sum(p.total_cost for p in baseline_plans) / len(baseline_plans)

    results: list[HypoResult] = []
    try:
        for cand in candidates:
            create_sql = _build_hypo_create_sql(cand)
            indexrelid: int | None = None
            hypo_index_name: str | None = None
            est_size_bytes: int | None = None

            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT indexrelid, indexname FROM hypopg_create_index(%s)",
                        (create_sql,),
                    )
                    row = cur.fetchone()
                    if row is None:
                        raise RuntimeError("hypopg_create_index returned no row")
                    indexrelid = int(row[0])
                    hypo_index_name = str(row[1])

                    cur.execute("SELECT hypopg_relation_size(%s)", (indexrelid,))
                    size_row = cur.fetchone()
                    est_size_bytes = (
                        int(size_row[0]) if size_row and size_row[0] is not None else None
                    )

                # hypopg_create_index lives in backend memory; run EXPLAIN across all
                # parameter sets so skew-sensitive candidates are evaluated fairly.
                hypo_plans = [
                    explain(
                        conn,
                        sql,
                        analyze=False,
                        params=pset,
                        statement_timeout_ms=statement_timeout_ms,
                    )
                    for pset in effective_sets
                ]
                hypo_cost = sum(p.total_cost for p in hypo_plans) / len(hypo_plans)
                used_plans = [p for p in hypo_plans if _plan_uses_index(p, hypo_index_name)]
                used = bool(used_plans)
                hypo_plan = used_plans[0] if used_plans else hypo_plans[0]
                if baseline_cost > 0:
                    reduction_pct = ((baseline_cost - hypo_cost) / baseline_cost) * 100.0
                else:
                    reduction_pct = 0.0

                threshold_pct = min_improvement * 100.0
                table_rows = row_est_map.get(cand.table_name.lower())
                if table_rows is not None and table_rows < 10_000:
                    passed = False
                    reason: str | None = (
                        f"Table {cand.table_name} has only ~{table_rows:,} estimated rows "
                        "(below the 10,000-row index threshold); sequential scan is already cheap."
                    )
                elif not used:
                    passed = False
                    reason = "Planner ignored the candidate index."
                elif reduction_pct < threshold_pct:
                    passed = False
                    reason = (
                        f"Estimated cost reduction ({reduction_pct:.1f}%) is below "
                        f"the {threshold_pct:.0f}% screening threshold."
                    )
                else:
                    passed = True
                    reason = None

                results.append(
                    HypoResult(
                        candidate=Candidate(
                            table_name=cand.table_name,
                            columns=cand.columns,
                            origin_rule=cand.origin_rule,
                            index_name=cand.index_name,
                            ddl=cand.ddl,
                            rollback_ddl=cand.rollback_ddl,
                            status="shortlisted" if passed else "screened_out",
                            status_reason=reason,
                        ),
                        baseline_cost=round(baseline_cost, 2),
                        hypo_cost=round(hypo_cost, 2),
                        cost_reduction_pct=round(reduction_pct, 2),
                        index_used=used,
                        est_size_bytes=est_size_bytes,
                        passed=passed,
                        reason=reason,
                        hypopg_index_name=hypo_index_name,
                        hypo_plan=hypo_plan,
                    )
                )
            finally:
                if indexrelid is not None:
                    with conn.cursor() as cur:
                        cur.execute("SELECT hypopg_drop_index(%s)", (indexrelid,))
                    conn.rollback()
    finally:
        with conn.cursor() as cur:
            cur.execute("SELECT hypopg_reset()")
        conn.rollback()

    results.sort(key=lambda r: (r.passed, r.cost_reduction_pct), reverse=True)
    shortlist = [r for r in results if r.passed][:shortlist_size]
    # Mark passed items beyond shortlist_size as screened_out due to shortlist cap.
    shortlisted_ids = {r.candidate.signature() for r in shortlist}
    final_results: list[HypoResult] = []
    for res in results:
        if res.passed and res.candidate.signature() not in shortlisted_ids:
            final_results.append(
                HypoResult(
                    candidate=Candidate(
                        table_name=res.candidate.table_name,
                        columns=res.candidate.columns,
                        origin_rule=res.candidate.origin_rule,
                        index_name=res.candidate.index_name,
                        ddl=res.candidate.ddl,
                        rollback_ddl=res.candidate.rollback_ddl,
                        status="screened_out",
                        status_reason=(
                            f"Ranked outside top {shortlist_size} shortlisted candidates."
                        ),
                    ),
                    baseline_cost=res.baseline_cost,
                    hypo_cost=res.hypo_cost,
                    cost_reduction_pct=res.cost_reduction_pct,
                    index_used=res.index_used,
                    est_size_bytes=res.est_size_bytes,
                    passed=False,
                    reason=f"Ranked outside top {shortlist_size} shortlisted candidates.",
                    hypopg_index_name=res.hypopg_index_name,
                    hypo_plan=res.hypo_plan,
                )
            )
        else:
            final_results.append(res)

    return shortlist, final_results, baseline_plan
