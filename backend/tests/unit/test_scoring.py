"""Unit tests for scoring formula, verdicts, overlap detection, and Spearman correlation."""

from __future__ import annotations

from app.engine.models import BenchmarkResult, Candidate, IndexColumnSpec
from app.engine.scoring import score, spearman_rank_correlation


def _cand(table: str, cols: tuple[str, ...]) -> Candidate:
    specs = tuple(IndexColumnSpec(name=c) for c in cols)
    idx_name = f"idx_{table}_{'_'.join(cols)}"
    return Candidate(
        table_name=table,
        columns=specs,
        origin_rule="test",
        index_name=idx_name,
        ddl=f"CREATE INDEX CONCURRENTLY {idx_name} ON {table} ({', '.join(cols)})",
        rollback_ddl=f"DROP INDEX CONCURRENTLY {idx_name}",
    )


def _bench(
    cand: Candidate,
    *,
    p50_before: float = 100.0,
    p50_after: float = 5.0,
    used: bool = True,
    idx_bytes: int = 4_000_000,
    tbl_bytes: int = 40_000_000,
    tps_before: float | None = 1000.0,
    tps_after: float | None = 960.0,
) -> BenchmarkResult:
    wh = (
        round(((tps_before - tps_after) / tps_before) * 100.0, 2)
        if tps_before and tps_after is not None
        else None
    )
    return BenchmarkResult(
        candidate=cand,
        p50_before_ms=p50_before,
        p95_before_ms=p50_before * 1.2,
        p50_ms=p50_after,
        p95_ms=p50_after * 1.2,
        mean_ms=p50_after,
        stddev_ms=0.5,
        index_used_actual=used,
        index_size_bytes=idx_bytes,
        table_size_bytes=tbl_bytes,
        build_ms=250.0,
        tps_before=tps_before,
        tps_after=tps_after,
        write_overhead_pct=wh,
    )


def test_recommends_strong_candidate_with_one_sentence_explanation() -> None:
    b = _bench(_cand("orders", ("customer_id", "created_at")), p50_before=100.0, p50_after=5.0)
    recs = score([b], query_weight=1.0, write_ratio=0.2)
    assert len(recs) == 1
    r = recs[0]
    assert r.verdict == "recommended"
    assert r.read_gain_pct == 95.0
    assert r.net_score > 0.8
    assert "95.0%" in r.explanation
    assert r.ddl.startswith("CREATE INDEX CONCURRENTLY")
    assert r.rollback_ddl.startswith("DROP INDEX CONCURRENTLY")


def test_unused_and_tiny_gain_are_not_recommended() -> None:
    unused = _bench(_cand("orders", ("status",)), used=False, p50_after=99.0)
    tiny = _bench(_cand("orders", ("currency",)), p50_before=100.0, p50_after=97.0)
    recs = score([unused, tiny])
    by_name = {r.candidate.index_name: r for r in recs}
    assert by_name["idx_orders_status"].verdict == "not_recommended"
    assert "unused" in (by_name["idx_orders_status"].reason or "").lower()
    assert by_name["idx_orders_currency"].verdict == "not_recommended"
    assert "5%" in (by_name["idx_orders_currency"].reason or "")


def test_high_write_penalty_and_modest_gain_are_optional() -> None:
    write_heavy = _bench(
        _cand("events", ("tenant_id", "created_at")),
        p50_before=100.0,
        p50_after=20.0,
        tps_before=1000.0,
        tps_after=800.0,  # 20% write penalty > 15%
    )
    modest = _bench(
        _cand("orders", ("total_cents",)),
        p50_before=100.0,
        p50_after=85.0,  # 15% gain (between 5% and 20%)
    )
    recs = score([write_heavy, modest])
    assert all(r.verdict == "optional" for r in recs)


def test_overlapping_recommended_candidates_keep_best_per_table() -> None:
    c_best = _bench(_cand("orders", ("customer_id", "created_at")), p50_before=100.0, p50_after=2.0)
    c_alt = _bench(_cand("orders", ("customer_id",)), p50_before=100.0, p50_after=15.0)
    recs = score([c_alt, c_best])
    verdicts = {r.candidate.index_name: r.verdict for r in recs}
    assert verdicts["idx_orders_customer_id_created_at"] == "recommended"
    assert verdicts["idx_orders_customer_id"] == "overlapping"


def test_small_workload_weight_can_downgrade_to_optional() -> None:
    b = _bench(_cand("orders", ("customer_id",)), p50_before=100.0, p50_after=50.0)
    # 50% gain * 0.05 weight = 0.025 < 0.05 threshold
    recs = score([b], query_weight=0.05, write_ratio=0.2)
    assert recs[0].verdict == "optional"


def test_spearman_rank_correlation() -> None:
    assert spearman_rank_correlation([1.0, 2.0, 3.0], [10.0, 20.0, 30.0]) == 1.0
    assert spearman_rank_correlation([1.0, 2.0, 3.0], [30.0, 20.0, 10.0]) == -1.0
    assert spearman_rank_correlation([1.0], [2.0]) is None
    assert spearman_rank_correlation([1.0, 1.0], [2.0, 3.0]) is None


def test_sort_covering_composite_beats_single_column_on_near_tie() -> None:
    # Single-column index slightly smaller -> slightly higher raw net_score,
    # while composite covers the sort order (S1).
    single = _bench(
        _cand("orders", ("customer_id",)),
        p50_before=10.0,
        p50_after=0.25,
        idx_bytes=1_300_000,
        tbl_bytes=18_000_000,
    )
    comp_cand = _cand("orders", ("customer_id", "created_at"))
    comp_cand = Candidate(
        table_name=comp_cand.table_name,
        columns=comp_cand.columns,
        origin_rule="sort_aware_composite",
        index_name=comp_cand.index_name,
        ddl=comp_cand.ddl,
        rollback_ddl=comp_cand.rollback_ddl,
    )
    composite = _bench(
        comp_cand,
        p50_before=10.0,
        p50_after=0.22,
        idx_bytes=3_200_000,
        tbl_bytes=18_000_000,
    )
    recs = score([single, composite], baseline_has_sort=True)
    by_name = {r.candidate.index_name: r.verdict for r in recs}
    assert by_name["idx_orders_customer_id_created_at"] == "recommended"
    assert by_name["idx_orders_customer_id"] == "overlapping"


def test_sort_covering_optional_composite_leads_but_keeps_write_warning() -> None:
    single = _bench(
        _cand("orders", ("customer_id",)),
        p50_before=10.0,
        p50_after=0.442,
        idx_bytes=1_300_000,
        tbl_bytes=100_000_000,
        tps_before=1000.0,
        tps_after=862.9,
    )
    composite_candidate = _cand("orders", ("customer_id", "created_at"))
    composite_candidate = Candidate(
        table_name=composite_candidate.table_name,
        columns=composite_candidate.columns,
        origin_rule="sort_aware_composite",
        index_name=composite_candidate.index_name,
        ddl=composite_candidate.ddl,
        rollback_ddl=composite_candidate.rollback_ddl,
    )
    composite = _bench(
        composite_candidate,
        p50_before=10.0,
        p50_after=0.319,
        idx_bytes=3_200_000,
        tbl_bytes=100_000_000,
        tps_before=1000.0,
        tps_after=847.2,
    )

    recs = score([single, composite], baseline_has_sort=True)

    assert recs[0].candidate.index_name == "idx_orders_customer_id_created_at"
    assert recs[0].verdict == "optional"
    assert "write penalty is high" in (recs[0].reason or "")
    assert recs[1].candidate.index_name == "idx_orders_customer_id"
    assert recs[1].verdict == "recommended"


def test_negative_write_overhead_phrasing_is_clear() -> None:
    b = _bench(
        _cand("orders", ("customer_id",)),
        p50_before=10.0,
        p50_after=0.2,
        tps_before=969.3,
        tps_after=1195.5,
    )
    recs = score([b])
    assert "no measurable write slowdown" in recs[0].explanation
    assert "-23.3%" not in recs[0].explanation
