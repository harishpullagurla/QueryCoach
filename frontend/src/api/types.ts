export interface PreflightCheck {
  name: string;
  passed: boolean;
  severity: "ok" | "warning" | "error";
  detail: string;
  fix_hint?: string | null;
}

export interface ConnectionRecord {
  id: string;
  name: string;
  host: string;
  port: number;
  dbname: string;
  username: string;
  sslmode: string;
  pg_version: string | null;
  status: string;
  preflight: {
    pg_version: string | null;
    pg_major: number | null;
    read_only_enforced: boolean;
    pg_stat_statements_ready: boolean;
    hypopg_available: boolean;
    checks: PreflightCheck[];
  } | null;
  created_at: string;
}

export interface QueryFingerprint {
  id: string;
  connection_id: string;
  fingerprint: string;
  normalized_sql: string;
  source: string;
  calls: number;
  total_ms: number;
  mean_ms: number;
  max_ms: number;
  rows: number;
  shared_blks_hit: number;
  shared_blks_read: number;
  impact_pct: number;
  collected_at: string;
}

export interface AnalysisJob {
  id: string;
  connection_id: string;
  fingerprint_id: string | null;
  sql_text: string;
  param_method: string | null;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  stage: string | null;
  progress_pct: number;
  config: Record<string, unknown>;
  stage_timings: Record<string, number>;
  error: string | null;
  environment: EnvironmentRecord | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  top_verdict: string | null;
}

export interface EnvironmentRecord {
  pg_version: string;
  settings: Record<string, unknown>;
  dataset_mode: string;
  sample_pct: number | null;
  container_limits: Record<string, unknown>;
  tool_versions: Record<string, unknown>;
  random_seed: number;
}

export interface JobEvent {
  id?: number;
  job_id: string;
  status?: string;
  stage: string | null;
  progress_pct: number;
  level: string;
  message: string;
  created_at: string;
}

export interface PlanFinding {
  id: string;
  type: string;
  severity: "info" | "warning" | "critical";
  node_path: string;
  message: string;
  metrics: Record<string, unknown>;
}

export interface PlanSnapshot {
  id: string;
  candidate_id: string | null;
  kind: "baseline" | "hypothetical" | "actual";
  total_cost: number;
  exec_ms: number | null;
  plan_json: Record<string, unknown>;
  findings: PlanFinding[];
}

export interface CandidateDetail {
  id: string;
  table_name: string;
  columns: { name: string; direction: string; nulls?: string | null }[];
  ddl: string;
  origin_rule: string;
  status: string;
  status_reason: string | null;
  hypo: {
    baseline_cost: number;
    hypo_cost: number;
    cost_reduction_pct: number;
    index_used: boolean;
    est_size_bytes: number | null;
  } | null;
  benchmark: {
    p50_before_ms: number;
    p95_before_ms: number;
    p50_ms: number;
    p95_ms: number;
    mean_ms: number;
    stddev_ms: number;
    index_used_actual: boolean;
    index_size_bytes: number;
    table_size_bytes: number;
    build_ms: number;
    tps_before: number | null;
    tps_after: number | null;
    write_overhead_pct: number | null;
    cache_mode: string;
  } | null;
  recommendation: {
    verdict: string;
    net_score: number;
    read_gain_pct: number;
    explanation: string;
    ddl: string;
    rollback_ddl: string;
    reason: string | null;
  } | null;
  runs: {
    kind: string;
    run_no: number;
    value: number;
    unit: string;
    param: Record<string, unknown> | null;
    cache_mode: string;
  }[];
}

export interface RecommendationOut {
  candidate_id: string;
  verdict: "recommended" | "optional" | "overlapping" | "not_recommended";
  net_score: number;
  ddl: string;
  rollback_ddl: string;
  read: {
    p50_before_ms: number;
    p50_after_ms: number;
    p95_before_ms: number;
    p95_after_ms: number;
    reduction_pct: number;
  };
  storage: {
    index_size_mb: number;
    index_size_bytes: number;
    build_seconds: number;
  };
  write: {
    tps_before: number | null;
    tps_after: number | null;
    overhead_pct: number | null;
  };
  hypo_cost_reduction_pct: number | null;
  cache_mode: string;
  explanation: string;
  reason: string | null;
}
