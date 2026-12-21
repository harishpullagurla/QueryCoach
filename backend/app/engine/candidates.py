"""B-tree candidate index generator and pruner (FR-12, FR-13, docs section 5.3)."""

from __future__ import annotations

import hashlib
import re

from app.engine.models import (
    Candidate,
    CandidateBatch,
    ColumnStat,
    ExistingIndex,
    IndexColumnSpec,
    QueryFeatures,
)

_PG_MAX_IDENT_LEN = 63
_NON_IDENT_RE = re.compile(r"[^a-z0-9_]+")


def _safe_index_name(table_name: str, columns: tuple[IndexColumnSpec, ...]) -> str:
    col_part = "_".join(_NON_IDENT_RE.sub("_", c.name.lower()) for c in columns)
    base = f"idx_{_NON_IDENT_RE.sub('_', table_name.lower())}_{col_part}"
    if len(base) <= _PG_MAX_IDENT_LEN:
        return base
    digest = hashlib.sha1(base.encode("utf-8")).hexdigest()[:8]
    return f"{base[: _PG_MAX_IDENT_LEN - 9]}_{digest}"


def _build_candidate(
    table_name: str,
    columns: tuple[IndexColumnSpec, ...],
    origin_rule: str,
) -> Candidate:
    idx_name = _safe_index_name(table_name, columns)
    cols_sql = ", ".join(c.to_sql() for c in columns)
    ddl = f"CREATE INDEX CONCURRENTLY {idx_name} ON {table_name} ({cols_sql})"
    rollback_ddl = f"DROP INDEX CONCURRENTLY {idx_name}"
    return Candidate(
        table_name=table_name.lower(),
        columns=columns,
        origin_rule=origin_rule,
        index_name=idx_name,
        ddl=ddl,
        rollback_ddl=rollback_ddl,
    )


def _selectivity_score(stat: ColumnStat | None) -> float:
    """Higher score = more selective (more distinct non-null values).

    PostgreSQL stores negative n_distinct as a fraction of total rows (-1.0 = unique).
    """
    if stat is None:
        return 0.0
    non_null_factor = max(0.0, 1.0 - stat.null_frac)
    if stat.n_distinct < 0:
        effective = abs(stat.n_distinct) * max(stat.row_estimate, 1)
    else:
        effective = stat.n_distinct
    return effective * non_null_factor


def _matching_prefix_index(
    cand: Candidate,
    existing: list[ExistingIndex],
) -> ExistingIndex | None:
    """Return an existing B-tree index that covers or has cand as a leading prefix."""
    cand_cols = [c.name.lower() for c in cand.columns]
    cand_dirs = [c.direction.upper() for c in cand.columns]
    for ex in existing:
        if ex.table_name.lower() != cand.table_name.lower():
            continue
        if ex.access_method != "btree":
            continue
        if len(ex.columns) < len(cand_cols):
            continue
        if list(ex.columns[: len(cand_cols)]) != cand_cols:
            continue
        # Direction must match (note: PostgreSQL B-trees can scan backwards for uniform reversal,
        # but mixed ASC/DESC requires matching direction; keep exact check conservative).
        if ex.directions:
            ex_dirs = [d.upper() for d in ex.directions[: len(cand_dirs)]]
            if ex_dirs != cand_dirs:
                continue
        return ex
    return None


def _dedupe_col_specs(
    specs: list[IndexColumnSpec], max_columns: int
) -> tuple[IndexColumnSpec, ...]:
    seen: set[str] = set()
    out: list[IndexColumnSpec] = []
    for spec in specs:
        key = spec.name.lower()
        if key not in seen:
            seen.add(key)
            out.append(
                IndexColumnSpec(name=key, direction=spec.direction.upper(), nulls=spec.nulls)
            )
        if len(out) >= max_columns:
            break
    return tuple(out)


def generate(
    features: QueryFeatures,
    stats: dict[tuple[str, str], ColumnStat] | None = None,
    existing: list[ExistingIndex] | None = None,
    *,
    max_columns: int = 4,
    max_candidates: int = 10,
) -> CandidateBatch:
    """Generate, rank, deduplicate, and prune B-tree index candidates.

    Ordering rule (docs section 5.3):
    - Equality columns first (most selective first using pg_stats)
    - When both range and ORDER BY exist, emit BOTH (eq..., sort...) and (eq..., range)
      variants so HypoPG determines which plan wins.
    - Otherwise equality -> one range column -> ORDER BY / GROUP BY.
    """
    stats_map = {(t.lower(), c.lower()): s for (t, c), s in (stats or {}).items()}
    existing_list = existing or []

    # Collect per-table features.
    tables_seen: list[str] = []
    for tbl in features.tables:
        if tbl.name.lower() not in tables_seen:
            tables_seen.append(tbl.name.lower())

    eq_by_table: dict[str, list[str]] = {}
    for col in features.equality_cols:
        eq_by_table.setdefault(col.table, []).append(col.column)
    range_by_table: dict[str, list[str]] = {}
    for col in features.range_cols:
        range_by_table.setdefault(col.table, []).append(col.column)
    order_by_table: dict[str, list[IndexColumnSpec]] = {}
    for ok in features.order_by:
        order_by_table.setdefault(ok.table, []).append(
            IndexColumnSpec(name=ok.column, direction=ok.direction, nulls=ok.nulls)
        )
    group_by_table: dict[str, list[str]] = {}
    for col in features.group_by:
        group_by_table.setdefault(col.table, []).append(col.column)

    # Sort equality columns within each table by descending selectivity.
    for tname, cols in eq_by_table.items():
        unique_cols = list(dict.fromkeys(cols))
        unique_cols.sort(
            key=lambda c: _selectivity_score(stats_map.get((tname, c))),
            reverse=True,
        )
        eq_by_table[tname] = unique_cols

    raw_candidates: list[Candidate] = []

    # Priority order: composite/sort-aware/join candidates first so caps keep highest value.
    # 1. Composite & sort-aware candidates per table.
    for tname in tables_seen:
        eq_specs = [IndexColumnSpec(name=c) for c in eq_by_table.get(tname, [])]
        rng_specs = [IndexColumnSpec(name=c) for c in range_by_table.get(tname, [])]
        ord_specs = order_by_table.get(tname, [])
        grp_specs = [IndexColumnSpec(name=c) for c in group_by_table.get(tname, [])]
        sort_or_group = ord_specs if ord_specs else grp_specs

        if eq_specs and ord_specs:
            # Sort-aware variant: WHERE a = ? ORDER BY b DESC (avoids Sort for LIMIT n)
            col_specs = _dedupe_col_specs(eq_specs + ord_specs, max_columns)
            if len(col_specs) >= 2:
                rule = "sort_aware_composite" if features.has_limit else "composite_eq_sort"
                raw_candidates.append(_build_candidate(tname, col_specs, rule))

        if eq_specs and rng_specs:
            # Equality before range rule (S9)
            col_specs = _dedupe_col_specs(eq_specs + rng_specs[:1], max_columns)
            if len(col_specs) >= 2:
                raw_candidates.append(_build_candidate(tname, col_specs, "composite_eq_range"))

        if not ord_specs and eq_specs and grp_specs:
            col_specs = _dedupe_col_specs(eq_specs + grp_specs, max_columns)
            if len(col_specs) >= 2:
                raw_candidates.append(_build_candidate(tname, col_specs, "composite_eq_group"))

        if not eq_specs and rng_specs and sort_or_group:
            col_specs = _dedupe_col_specs(rng_specs[:1] + sort_or_group, max_columns)
            if len(col_specs) >= 2:
                raw_candidates.append(_build_candidate(tname, col_specs, "composite_range_sort"))

        if len(eq_specs) >= 2:
            col_specs = _dedupe_col_specs(eq_specs, max_columns)
            if len(col_specs) >= 2:
                raw_candidates.append(_build_candidate(tname, col_specs, "composite_eq"))

    # 2. Join candidates (inner/right side first, then left side, plus join+filter composites).
    for jk in features.join_keys:
        for tname, jcol in ((jk.right_table, jk.right_column), (jk.left_table, jk.left_column)):
            eq_specs = [IndexColumnSpec(name=c) for c in eq_by_table.get(tname, [])]
            if eq_specs:
                col_specs = _dedupe_col_specs(eq_specs + [IndexColumnSpec(name=jcol)], max_columns)
                if len(col_specs) >= 2:
                    raw_candidates.append(_build_candidate(tname, col_specs, "join_with_filter"))
            raw_candidates.append(
                _build_candidate(tname, (IndexColumnSpec(name=jcol),), "join_key")
            )

    # 3. Single-column candidates for every equality, range, and sort column.
    for tname in tables_seen:
        for cname in eq_by_table.get(tname, []):
            raw_candidates.append(
                _build_candidate(tname, (IndexColumnSpec(name=cname),), "single_equality")
            )
        for cname in range_by_table.get(tname, []):
            raw_candidates.append(
                _build_candidate(tname, (IndexColumnSpec(name=cname),), "single_range")
            )
        for spec in order_by_table.get(tname, []):
            raw_candidates.append(_build_candidate(tname, (spec,), "single_sort"))

    # Deduplicate and prune against existing indexes (FR-13, S7, S10).
    kept: list[Candidate] = []
    pruned: list[Candidate] = []
    seen_sigs: set[tuple[str, tuple[tuple[str, str, str | None], ...]]] = set()

    for cand in raw_candidates:
        sig = cand.signature()
        if sig in seen_sigs:
            continue
        seen_sigs.add(sig)

        covering = _matching_prefix_index(cand, existing_list)
        if covering is not None:
            reason = (
                f"Already covered by existing index {covering.index_name} "
                f"({', '.join(covering.columns)})"
            )
            if len(covering.columns) > len(cand.columns):
                reason = (
                    f"Redundant prefix of existing index {covering.index_name} "
                    f"({', '.join(covering.columns)})"
                )
            pruned.append(
                Candidate(
                    table_name=cand.table_name,
                    columns=cand.columns,
                    origin_rule=cand.origin_rule,
                    index_name=cand.index_name,
                    ddl=cand.ddl,
                    rollback_ddl=cand.rollback_ddl,
                    status="pruned",
                    status_reason=reason,
                )
            )
            continue

        if len(kept) < max_candidates:
            kept.append(cand)

    return CandidateBatch(candidates=tuple(kept), pruned=tuple(pruned))
