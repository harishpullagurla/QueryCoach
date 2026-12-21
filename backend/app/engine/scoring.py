"""Candidate scoring, verdict decision rules, and plain-language explanations (FR-21 to FR-23)."""

from __future__ import annotations

from collections.abc import Sequence

from app.engine.models import BenchmarkResult, Plan, RecommendationResult
from app.engine.plans import iter_nodes


def _plan_has_sort(plan: Plan | None) -> bool:
    if plan is None:
        return False
    return any(n.node_type == "Sort" for n in iter_nodes(plan.root))


def _format_size(size_bytes: int) -> str:
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.0f} KB"
    return f"{size_bytes} B"


def _write_summary_phrase(write_overhead_pct: float | None) -> str:
    if write_overhead_pct is None:
        return ""
    if write_overhead_pct > 1.0:
        return f" with {write_overhead_pct:.1f}% write overhead"
    return " with no measurable write slowdown"


def _one_sentence_explanation(
    bench: BenchmarkResult,
    verdict: str,
    read_gain_pct: float,
    reason: str | None,
    *,
    residual_sort: bool = False,
) -> str:
    cols = ", ".join(c.to_sql() for c in bench.candidate.columns)
    size_str = _format_size(bench.index_size_bytes)
    write_str = _write_summary_phrase(bench.write_overhead_pct)

    if verdict == "recommended":
        sort_note = (
            " Note: this plan still keeps an explicit Sort step for larger result sets."
            if residual_sort
            else ""
        )
        return (
            f"Indexing {bench.candidate.table_name} ({cols}) cuts median latency by "
            f"{read_gain_pct:.1f}% ({bench.p50_before_ms:.1f} ms to {bench.p50_ms:.1f} ms) "
            f"for {size_str} of storage{write_str}.{sort_note}"
        )
    if verdict == "optional":
        return (
            f"Indexing {bench.candidate.table_name} ({cols}) gives a {read_gain_pct:.1f}% "
            f"latency change for {size_str} of storage{write_str}, so weigh the trade-off "
            f"({reason or 'modest gain or elevated write cost'})."
        )
    if verdict == "overlapping":
        return (
            f"Skipped because a higher-scoring index on {bench.candidate.table_name} "
            f"already delivers better overall value than ({cols})."
        )
    return (
        f"Not recommended: {reason or 'the measured benefit did not justify the index cost'}."
    )


def recommendation_rank_key(
    verdict: str,
    net_score: float,
    *,
    sort_covering: bool,
    baseline_has_sort: bool,
    comparison_score: float | None,
) -> tuple[int, float, int]:
    """Rank measured options while allowing a near-tie sort index to lead as optional.

    An optional verdict remains visible and retains its write-cost warning. For a baseline
    Sort, a used sort-covering candidate within 0.03 net-score points of a same-table
    single-column candidate may lead the list; it is never relabeled as recommended.
    """
    verdict_rank = {"recommended": 3, "optional": 2, "overlapping": 1, "not_recommended": 0}
    rank = verdict_rank.get(verdict, 0)
    near_tie = comparison_score is not None and abs(net_score - comparison_score) <= 0.03
    if baseline_has_sort and sort_covering and near_tie and verdict in {"recommended", "optional"}:
        return (3, net_score + 0.03, rank)
    return (rank, net_score, 0)


def score(
    results: Sequence[BenchmarkResult],
    *,
    query_weight: float = 1.0,
    write_ratio: float = 0.2,
    weight_write: float = 1.0,
    weight_storage: float = 0.1,
    hypo_gains: dict[str, float] | None = None,
    baseline_has_sort: bool = False,
    table_row_estimates: dict[str, int] | None = None,
) -> list[RecommendationResult]:
    """Compute net_score, assign verdicts, and resolve overlapping indexes per table.

    Formula (docs section 5.6):
        read_gain     = (p50_before - p50_after) / p50_before
        write_penalty = (tps_before - tps_after) / tps_before
        net_score     = read_gain * query_weight
                        - weight_write * write_penalty * write_ratio
                        - weight_storage * (index_size / table_size)

    Tie-breaker for sort-heavy queries (S1): when a baseline query sorts rows and a
    composite candidate covers the sort order (eliminating Sort in practice or matching
    a single-column candidate within 3% latency/net_score), prefer the composite so
    hot/skewed keys avoid expensive sorts.
    """
    hypo_map = hypo_gains or {}
    inferred_sort = baseline_has_sort or any(
        b.candidate.origin_rule in {"sort_aware_composite", "composite_eq_sort"} for b in results
    )
    prelim: list[RecommendationResult] = []
    sort_free_map: dict[str, bool] = {}

    for bench in results:
        if bench.p50_before_ms > 0:
            read_gain = (bench.p50_before_ms - bench.p50_ms) / bench.p50_before_ms
        else:
            read_gain = 0.0
        read_gain_pct = read_gain * 100.0

        if bench.tps_before and bench.tps_before > 0 and bench.tps_after is not None:
            write_penalty = max(0.0, (bench.tps_before - bench.tps_after) / bench.tps_before)
        else:
            write_penalty = 0.0

        if bench.table_size_bytes > 0:
            size_ratio = bench.index_size_bytes / bench.table_size_bytes
        else:
            size_ratio = 0.0

        net_score = (
            read_gain * query_weight
            - weight_write * write_penalty * write_ratio
            - weight_storage * size_ratio
        )

        # Track whether the candidate eliminates an explicit Sort on the baseline query.
        actual_has_sort = _plan_has_sort(bench.actual_plan)
        is_sort_covering = (
            bench.candidate.origin_rule in {"sort_aware_composite", "composite_eq_sort"}
            and len(bench.candidate.columns) >= 2
        )
        eliminates_sort = inferred_sort and (
            (bench.actual_plan is not None and not actual_has_sort) or is_sort_covering
        )
        sort_free_map[bench.candidate.index_name] = eliminates_sort

        # Decision rules (docs section 5.6 + tiny-table threshold section 5.7)
        row_est_map = {k.lower(): v for k, v in (table_row_estimates or {}).items()}
        table_rows = row_est_map.get(bench.candidate.table_name.lower())
        reason: str | None = None
        if table_rows is not None and table_rows < 10_000:
            verdict = "not_recommended"
            reason = (
                f"Table {bench.candidate.table_name} has only ~{table_rows:,} estimated rows "
                "(below the 10,000-row index threshold); sequential scan is already cheap."
            )
        elif not bench.index_used_actual:
            verdict = "not_recommended"
            reason = "Unused by the planner in practice inside the sandbox."
        elif read_gain < 0.05:
            verdict = "not_recommended"
            reason = f"Measured median latency gain ({read_gain_pct:.1f}%) is under 5%."
        elif read_gain < 0.20 or write_penalty > 0.15:
            verdict = "optional"
            parts: list[str] = []
            if read_gain < 0.20:
                parts.append(f"gain is modest ({read_gain_pct:.1f}%)")
            if write_penalty > 0.15:
                parts.append(f"write penalty is high ({write_penalty * 100:.1f}%)")
            reason = "; ".join(parts)
        elif net_score > 0.05 and read_gain >= 0.20:
            verdict = "recommended"
        else:
            verdict = "optional"
            reason = f"net score ({net_score:.3f}) is below 0.05 after workload weighting."

        residual_sort = inferred_sort and actual_has_sort and not is_sort_covering
        prelim.append(
            RecommendationResult(
                candidate=bench.candidate,
                verdict=verdict,
                net_score=round(net_score, 4),
                read_gain_pct=round(read_gain_pct, 2),
                explanation=_one_sentence_explanation(
                    bench, verdict, read_gain_pct, reason, residual_sort=residual_sort
                ),
                ddl=bench.candidate.ddl,
                rollback_ddl=bench.candidate.rollback_ddl,
                reason=reason,
                benchmark=bench,
                hypo_cost_reduction_pct=hypo_map.get(bench.candidate.index_name),
            )
        )

    # Prefer a sort-covering composite on near-ties with a same-table single-column index.
    # The optional verdict remains intact if its measured write cost crosses the threshold.
    best_single_score: dict[str, float] = {}
    for result in prelim:
        if (
            len(result.benchmark.candidate.columns) == 1
            and result.verdict in {"recommended", "optional"}
        ):
            table = result.benchmark.candidate.table_name.lower()
            best_single_score[table] = max(
                best_single_score.get(table, float("-inf")), result.net_score
            )
    prelim.sort(
        key=lambda result: recommendation_rank_key(
            result.verdict,
            result.net_score,
            sort_covering=sort_free_map.get(result.candidate.index_name, False),
            baseline_has_sort=inferred_sort,
            comparison_score=best_single_score.get(result.candidate.table_name.lower()),
        ),
        reverse=True,
    )

    # Keep highest ranked recommended per table; mark others on the same table as overlapping.
    winner_tables: set[str] = set()
    final: list[RecommendationResult] = []
    for rec in prelim:
        if rec.verdict == "recommended":
            tbl = rec.candidate.table_name.lower()
            if tbl in winner_tables:
                reason = (
                    f"Overlaps with a higher-scoring recommended index on {tbl}"
                    + (
                        " (and leaves an explicit Sort step)."
                        if inferred_sort and _plan_has_sort(rec.benchmark.actual_plan)
                        else "."
                    )
                )
                final.append(
                    RecommendationResult(
                        candidate=rec.candidate,
                        verdict="overlapping",
                        net_score=rec.net_score,
                        read_gain_pct=rec.read_gain_pct,
                        explanation=_one_sentence_explanation(
                            rec.benchmark, "overlapping", rec.read_gain_pct, reason
                        ),
                        ddl=rec.ddl,
                        rollback_ddl=rec.rollback_ddl,
                        reason=reason,
                        benchmark=rec.benchmark,
                        hypo_cost_reduction_pct=rec.hypo_cost_reduction_pct,
                    )
                )
                continue
            winner_tables.add(tbl)
        final.append(rec)

    return final


def _average_ranks(values: Sequence[float]) -> list[float]:
    n = len(values)
    indexed = sorted(enumerate(values), key=lambda p: p[1])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg
        i = j + 1
    return ranks


def spearman_rank_correlation(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    """Compute Spearman rank correlation between HypoPG and measured gains (docs section 9.3)."""
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    rx = _average_ranks(xs)
    ry = _average_ranks(ys)
    mx = sum(rx) / len(rx)
    my = sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True))
    den_x = sum((a - mx) ** 2 for a in rx) ** 0.5
    den_y = sum((b - my) ** 2 for b in ry) ** 0.5
    if den_x == 0.0 or den_y == 0.0:
        return None
    return round(float(num / (den_x * den_y)), 4)
