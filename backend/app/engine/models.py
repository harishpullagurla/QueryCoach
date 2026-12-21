"""Pure-Python domain dataclasses shared across the QueryCoach analysis engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Fingerprint:
    """Normalized query text and stable SHA-256 hash."""

    hash: str
    normalized_sql: str


@dataclass(frozen=True)
class QueryStat:
    """Aggregated query execution statistics collected from PostgreSQL."""

    fingerprint: str
    normalized_sql: str
    calls: int
    total_ms: float
    mean_ms: float
    max_ms: float
    rows: int
    shared_blks_hit: int
    shared_blks_read: int
    impact_pct: float = 0.0
    source: str = "pg_stat_statements"
    queryid: int | None = None


@dataclass(frozen=True)
class PreflightCheck:
    """Single preflight check result with remediation hint."""

    name: str
    passed: bool
    severity: str  # ok | warning | error
    detail: str
    fix_hint: str | None = None


@dataclass(frozen=True)
class PreflightReport:
    """Aggregate result of target database preflight checks."""

    pg_version: str | None
    pg_major: int | None
    read_only_enforced: bool
    pg_stat_statements_ready: bool
    hypopg_available: bool
    checks: tuple[PreflightCheck, ...]

    @property
    def ready(self) -> bool:
        return all(c.passed or c.severity != "error" for c in self.checks)


@dataclass
class PlanNode:
    """Parsed PostgreSQL EXPLAIN JSON node."""

    node_path: str
    node_type: str
    relation: str | None = None
    alias: str | None = None
    schema_name: str | None = None
    filter: str | None = None
    index_name: str | None = None
    index_cond: str | None = None
    recheck_cond: str | None = None
    sort_key: tuple[str, ...] = ()
    sort_method: str | None = None
    sort_space_type: str | None = None
    hash_batches: int | None = None
    startup_cost: float = 0.0
    total_cost: float = 0.0
    plan_rows: float = 0.0
    actual_rows: float | None = None
    actual_loops: float | None = None
    actual_startup_time_ms: float | None = None
    actual_total_time_ms: float | None = None
    rows_removed_by_filter: float | None = None
    heap_fetches: float | None = None
    shared_hit_blocks: int = 0
    shared_read_blocks: int = 0
    exclusive_time_ms: float | None = None
    time_share_pct: float = 0.0
    cost_share_pct: float = 0.0
    children: list[PlanNode] = field(default_factory=list)


@dataclass(frozen=True)
class Plan:
    """Parsed PostgreSQL execution plan."""

    sql: str
    root: PlanNode
    raw_json: dict[str, Any]
    total_cost: float
    analyzed: bool
    param_method: str = "none"  # none | user_supplied | generic_plan
    planning_time_ms: float | None = None
    execution_time_ms: float | None = None


@dataclass(frozen=True)
class Finding:
    """Plain-language explanation of an expensive plan node (FR-09, FR-10)."""

    type: str
    severity: str  # info | warning | critical
    node_path: str
    message: str
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class IndexColumnSpec:
    """Single key column inside a B-tree index definition."""

    name: str
    direction: str = "ASC"  # ASC | DESC
    nulls: str | None = None  # FIRST | LAST | None

    def to_sql(self) -> str:
        direction = self.direction.upper()
        parts = [self.name]
        if direction == "DESC":
            parts.append("DESC")
        if self.nulls:
            nulls = self.nulls.upper()
            # Omit PostgreSQL's implicit defaults (DESC -> NULLS FIRST, ASC -> NULLS LAST).
            is_default = (direction == "DESC" and nulls == "FIRST") or (
                direction == "ASC" and nulls == "LAST"
            )
            if not is_default:
                parts.append(f"NULLS {nulls}")
        return " ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "direction": self.direction.upper(), "nulls": self.nulls}


@dataclass(frozen=True)
class TableRef:
    """Resolved physical table reference in a query."""

    name: str
    alias: str | None = None
    schema_name: str | None = None


@dataclass(frozen=True)
class ColumnRef:
    """Column reference resolved to a physical table name."""

    table: str
    column: str


@dataclass(frozen=True)
class JoinKey:
    """Equi-join predicate between two physical tables."""

    left_table: str
    left_column: str
    right_table: str
    right_column: str
    join_type: str = "INNER"


@dataclass(frozen=True)
class OrderKey:
    """ORDER BY item resolved to a table and column."""

    table: str
    column: str
    direction: str = "ASC"
    nulls: str | None = None


@dataclass(frozen=True)
class QueryFeatures:
    """SQL features extracted from a parsed AST (FR-11, docs section 5.3)."""

    tables: tuple[TableRef, ...] = ()
    aliases: dict[str, str] = field(default_factory=dict)
    equality_cols: tuple[ColumnRef, ...] = ()
    range_cols: tuple[ColumnRef, ...] = ()
    join_keys: tuple[JoinKey, ...] = ()
    order_by: tuple[OrderKey, ...] = ()
    group_by: tuple[ColumnRef, ...] = ()
    projected_cols: tuple[ColumnRef, ...] = ()
    has_limit: bool = False


@dataclass(frozen=True)
class ColumnStat:
    """PostgreSQL pg_stats summary for a table column."""

    table_name: str
    column_name: str
    n_distinct: float = 0.0
    null_frac: float = 0.0
    correlation: float = 0.0
    row_estimate: int = 0


@dataclass(frozen=True)
class ExistingIndex:
    """Existing B-tree (or other) index read from pg_index catalogs."""

    index_name: str
    table_name: str
    columns: tuple[str, ...]
    directions: tuple[str, ...] = ()
    is_unique: bool = False
    is_primary: bool = False
    definition: str = ""
    access_method: str = "btree"


@dataclass(frozen=True)
class Candidate:
    """Proposed B-tree index candidate (FR-12, FR-13)."""

    table_name: str
    columns: tuple[IndexColumnSpec, ...]
    origin_rule: str
    index_name: str
    ddl: str
    rollback_ddl: str
    status: str = "generated"  # generated | pruned | screened_out | shortlisted | benchmarked
    status_reason: str | None = None

    def signature(self) -> tuple[str, tuple[tuple[str, str, str | None], ...]]:
        return (
            self.table_name.lower(),
            tuple((c.name.lower(), c.direction.upper(), c.nulls) for c in self.columns),
        )


@dataclass(frozen=True)
class CandidateBatch:
    """Output of candidate generation including explicitly pruned entries."""

    candidates: tuple[Candidate, ...]
    pruned: tuple[Candidate, ...]


@dataclass(frozen=True)
class HypoResult:
    """HypoPG screening outcome for a single candidate (FR-15, FR-16)."""

    candidate: Candidate
    baseline_cost: float
    hypo_cost: float
    cost_reduction_pct: float
    index_used: bool
    est_size_bytes: int | None
    passed: bool
    reason: str | None = None
    hypopg_index_name: str | None = None
    hypo_plan: Plan | None = None


@dataclass(frozen=True)
class BenchmarkRunRecord:
    """Single raw read or write benchmark measurement (docs section 6.1)."""

    kind: str  # read | write
    run_no: int
    value: float
    unit: str  # ms | tps
    candidate_index_name: str | None = None  # None = baseline
    param_json: dict[str, Any] | None = None
    cache_mode: str = "warm"


@dataclass(frozen=True)
class BenchmarkResult:
    """Aggregated sandbox benchmark measurements for one candidate (FR-18 to FR-20)."""

    candidate: Candidate
    p50_before_ms: float
    p95_before_ms: float
    p50_ms: float
    p95_ms: float
    mean_ms: float
    stddev_ms: float
    index_used_actual: bool
    index_size_bytes: int
    table_size_bytes: int
    build_ms: float
    tps_before: float | None = None
    tps_after: float | None = None
    write_overhead_pct: float | None = None
    cache_mode: str = "warm"
    actual_plan: Plan | None = None
    raw_runs: tuple[BenchmarkRunRecord, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class EnvironmentRecord:
    """Reproducibility record captured per analysis job (NFR-06)."""

    pg_version: str
    settings: dict[str, Any]
    dataset_mode: str  # full | sampled
    sample_pct: int | None
    container_limits: dict[str, Any]
    tool_versions: dict[str, Any]
    random_seed: int


@dataclass(frozen=True)
class RecommendationResult:
    """Final scored recommendation for a benchmarked candidate (FR-21 to FR-23)."""

    candidate: Candidate
    verdict: str  # recommended | optional | not_recommended | overlapping
    net_score: float
    read_gain_pct: float
    explanation: str
    ddl: str
    rollback_ddl: str
    reason: str | None
    benchmark: BenchmarkResult
    hypo_cost_reduction_pct: float | None = None
