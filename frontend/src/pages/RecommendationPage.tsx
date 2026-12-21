import { useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ChevronDown,
  ChevronRight,
  Download,
  HardDrive,
  Sparkles,
  TrendingDown,
  Zap,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
} from "recharts";

import { api, fmtBytes } from "../api/client";
import type { CandidateDetail } from "../api/types";
import { PlanTree } from "../components/PlanTree";
import { CodeBlock } from "../components/ui/CodeBlock";
import { Modal } from "../components/ui/Modal";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  DataTag,
  EmptyState,
  Skeleton,
  type BadgeTone,
} from "../components/ui/Primitives";
import { useToast } from "../components/ui/Toast";

function verdictTone(verdict: string): BadgeTone {
  if (verdict === "recommended") return "success";
  if (verdict === "optional") return "warning";
  if (verdict === "overlapping" || verdict === "pruned") return "neutral";
  if (verdict === "shortlisted") return "indigo";
  return "danger";
}

function formatWriteImpact(overheadPct: number | null | undefined): {
  headline: string;
  sub: string;
  color: string;
} {
  if (overheadPct == null) {
    return { headline: "n/a", sub: "Write benchmark not run", color: "var(--text-muted)" };
  }
  const tpsDelta = -overheadPct;
  if (overheadPct > 1.0) {
    return {
      headline: `${tpsDelta.toFixed(1)}% TPS`,
      sub: `${overheadPct.toFixed(1)}% measured write overhead`,
      color: overheadPct > 15 ? "var(--danger-text)" : "var(--warning-text)",
    };
  }
  return {
    headline: `${tpsDelta >= 0 ? "+" : ""}${tpsDelta.toFixed(1)}% TPS`,
    sub: "No slowdown detected (short-run TPS variance)",
    color: "var(--success-text)",
  };
}

function CollapsibleSection({
  title,
  summary,
  defaultOpen = false,
  children,
}: {
  title: string;
  summary?: string;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="qc-collapsible">
      <button
        type="button"
        className="qc-collapsible-trigger"
        aria-expanded={open}
        onClick={() => setOpen((prev) => !prev)}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
          {open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
          <span style={{ fontWeight: 600, fontSize: 14 }}>{title}</span>
          {summary && (
            <span
              style={{
                fontSize: 12,
                color: "var(--text-muted)",
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              }}
            >
              {summary}
            </span>
          )}
        </div>
        <span style={{ fontSize: 12, color: "var(--text-subtle)", flexShrink: 0 }}>
          {open ? "Hide" : "Show"}
        </span>
      </button>
      {open && <div className="qc-collapsible-body">{children}</div>}
    </div>
  );
}

export function RecommendationPage({
  jobId,
  onSelectJob,
  onNewAnalysis,
}: {
  jobId: string | null;
  onSelectJob: (id: string) => void;
  onNewAnalysis: () => void;
}) {
  const toast = useToast();
  const [selectedCandidate, setSelectedCandidate] = useState<CandidateDetail | null>(null);

  const listQuery = useQuery({
    queryKey: ["analyses"],
    queryFn: api.listAnalyses,
  });

  const succeededJobs = (listQuery.data ?? []).filter((j) => j.status === "succeeded");
  const activeId = jobId ?? succeededJobs[0]?.id ?? null;

  const jobQuery = useQuery({
    queryKey: ["analysis", activeId],
    queryFn: () => api.getAnalysis(activeId!),
    enabled: Boolean(activeId),
  });
  const recsQuery = useQuery({
    queryKey: ["recommendations", activeId],
    queryFn: () => api.getRecommendations(activeId!),
    enabled: Boolean(activeId),
  });
  const candsQuery = useQuery({
    queryKey: ["candidates", activeId],
    queryFn: () => api.getCandidates(activeId!),
    enabled: Boolean(activeId),
  });
  const plansQuery = useQuery({
    queryKey: ["plans", activeId],
    queryFn: () => api.getPlans(activeId!),
    enabled: Boolean(activeId),
  });

  if (!jobId && listQuery.isLoading) {
    return (
      <div className="qc-stack">
        <div className="qc-page-header">
          <div>
            <h1 className="qc-page-title">Recommendations</h1>
            <p className="qc-page-desc">
              Every verdict combines sandbox-measured latency gain, disk storage, and{" "}
              <span className="mono">pgbench</span> write throughput change.
            </p>
          </div>
        </div>
        <Card>
          <div className="qc-stack">
            <Skeleton height={24} width="40%" />
            <Skeleton height={48} />
            <Skeleton height={64} />
          </div>
        </Card>
        <div className="qc-grid-3">
          <Skeleton height={180} />
          <Skeleton height={180} />
          <Skeleton height={180} />
        </div>
      </div>
    );
  }

  if (!activeId) {
    return (
      <EmptyState
        icon={Sparkles}
        title="No recommendations yet"
        description="Run a sandbox analysis to receive measured index verdicts, latency comparisons, write overhead, and production-safe DDL."
        action={
          <Button variant="primary" onClick={onNewAnalysis}>
            Start New Analysis
          </Button>
        }
      />
    );
  }

  const job = jobQuery.data;
  const recs = recsQuery.data ?? [];
  const top = recs[0];
  const candidates = candsQuery.data ?? [];
  const plans = plansQuery.data ?? [];
  const baselinePlan = plans.find((p) => p.kind === "baseline");
  const winnerPlan = top
    ? plans.find((p) => p.kind === "actual" && p.candidate_id === top.candidate_id)
    : undefined;

  const latencyData = top
    ? [
        { metric: "p50", Before: top.read.p50_before_ms, After: top.read.p50_after_ms },
        { metric: "p95", Before: top.read.p95_before_ms, After: top.read.p95_after_ms },
      ]
    : [];

  const hypoVsActualData = candidates
    .filter((c) => c.hypo && c.recommendation)
    .map((c) => ({
      name: `${c.table_name}(${c.columns.map((x) => x.name).join(",")})`,
      "HypoPG Est. (%)": c.hypo!.cost_reduction_pct,
      "Measured p50 (%)": c.recommendation!.read_gain_pct,
    }));

  const scatterData = candidates
    .filter((c) => c.benchmark && c.recommendation)
    .map((c) => ({
      name: `${c.table_name}(${c.columns.map((x) => x.name).join(",")})`,
      readGain: c.recommendation!.read_gain_pct,
      writeTpsDelta: -(c.benchmark!.write_overhead_pct ?? 0),
      sizeMb: Number((c.benchmark!.index_size_bytes / (1024 * 1024)).toFixed(2)),
    }));

  const writeInfo = formatWriteImpact(top?.write.overhead_pct);

  const envSettings = (job?.environment?.settings ?? {}) as Record<string, unknown>;
  const writeRatioCfg =
    typeof envSettings.write_ratio === "number"
      ? envSettings.write_ratio
      : typeof job?.config?.write_ratio === "number"
        ? job.config.write_ratio
        : 0.2;
  const writeRatioExplicit =
    typeof envSettings.write_ratio === "number" || typeof job?.config?.write_ratio === "number";
  const writeRepsCfg =
    typeof envSettings.write_reps === "number"
      ? envSettings.write_reps
      : typeof job?.config?.write_reps === "number"
        ? job.config.write_reps
        : 1;
  const writeSecondsCfg =
    typeof envSettings.write_seconds === "number"
      ? envSettings.write_seconds
      : typeof job?.config?.write_seconds === "number"
        ? job.config.write_seconds
        : 10;
  const paramSetCount =
    typeof envSettings.param_set_count === "number" ? envSettings.param_set_count : 0;
  const isShortWriteRun =
    top?.write.tps_before !== null && (writeRepsCfg < 3 || writeSecondsCfg < 30);

  const handleExport = async () => {
    try {
      await api.downloadReport(activeId);
      toast.push("Markdown report downloaded.", "success");
    } catch (err) {
      toast.push((err as Error).message, "error");
    }
  };

  return (
    <div className="qc-stack">
      <div className="qc-page-header">
        <div>
          <h1 className="qc-page-title">Recommendations</h1>
          <p className="qc-page-desc">
            Every verdict combines sandbox-measured latency gain, disk storage, and{" "}
            <span className="mono">pgbench</span> write throughput change.
          </p>
        </div>
        <div className="qc-header-actions">
          {succeededJobs.length > 0 && (
            <select
              className="qc-select"
              style={{ maxWidth: 280 }}
              value={activeId}
              onChange={(e) => onSelectJob(e.target.value)}
              aria-label="Select completed analysis"
            >
              {succeededJobs.map((j) => (
                <option key={j.id} value={j.id}>
                  [{j.top_verdict ?? "done"}] {j.sql_text.slice(0, 36)}…
                </option>
              ))}
            </select>
          )}
          <Button variant="primary" onClick={() => void handleExport()}>
            <Download size={14} /> Export Markdown
          </Button>
        </div>
      </div>

      {recsQuery.isLoading ? (
        <div className="qc-stack">
          <Card>
            <div className="qc-stack">
              <Skeleton height={24} width="35%" />
              <Skeleton height={52} />
            </div>
          </Card>
          <div className="qc-grid-3">
            <Skeleton height={180} />
            <Skeleton height={180} />
            <Skeleton height={180} />
          </div>
        </div>
      ) : top ? (
        <>
          <div className="qc-card-hero">
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: 10,
                marginBottom: 12,
              }}
            >
              <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                <Badge tone={verdictTone(top.verdict)}>
                  {top.verdict.replace("_", " ")}
                </Badge>
                <span className="mono" style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
                  Net score <strong>{top.net_score.toFixed(3)}</strong>
                </span>
                <span className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
                  Write share: {Math.round(writeRatioCfg * 100)}%
                  {writeRatioExplicit ? "" : " (default)"}
                  {paramSetCount > 1 ? ` · ${paramSetCount} param sets` : ""}
                </span>
              </div>
              <DataTag kind="measured" label={`Sandbox · ${top.cache_mode} cache`} />
            </div>

            <p
              style={{
                margin: "0 0 18px",
                fontSize: 16.5,
                fontWeight: 600,
                letterSpacing: "-0.015em",
                lineHeight: 1.45,
                color: "var(--text)",
              }}
            >
              {top.explanation}
            </p>

            <div className="qc-grid-2">
              <CodeBlock code={`${top.ddl};`} label="Apply DDL (manual)" />
              <CodeBlock code={`${top.rollback_ddl};`} label="Rollback DDL" />
            </div>
          </div>

          <div className="qc-grid-3">
            <Card>
              <CardHeader
                title={
                  <>
                    <TrendingDown size={15} color="#10B981" /> Read Latency
                  </>
                }
                action={<DataTag kind="measured" label="ms" />}
              />
              <div
                className="qc-metric-val"
                style={{
                  color:
                    top.read.reduction_pct >= 20 ? "var(--success-text)" : "var(--warning-text)",
                }}
              >
                {top.read.reduction_pct >= 0 ? "-" : "+"}
                {Math.abs(top.read.reduction_pct).toFixed(1)}%
              </div>
              <div className="qc-metric-foot" style={{ marginTop: 4, marginBottom: 10 }}>
                p50: <span className="mono">{top.read.p50_before_ms} → {top.read.p50_after_ms} ms</span>
              </div>
              <div style={{ width: "100%", height: 145 }}>
                <ResponsiveContainer>
                  <BarChart data={latencyData} margin={{ top: 6, right: 8, left: -12, bottom: 2 }}>
                    <XAxis dataKey="metric" interval={0} tickLine={false} axisLine={false} />
                    <YAxis tickLine={false} axisLine={false} />
                    <Tooltip
                      contentStyle={{
                        background: "var(--surface-elevated)",
                        border: "1px solid var(--border)",
                        borderRadius: 8,
                        color: "var(--text)",
                        fontSize: 12,
                      }}
                    />
                    <Legend wrapperStyle={{ fontSize: 11.5 }} />
                    <Bar dataKey="Before" fill="#94A3B8" radius={[4, 4, 0, 0]} />
                    <Bar dataKey="After" fill="#10B981" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </Card>

            <Card>
              <CardHeader
                title={
                  <>
                    <HardDrive size={15} color="var(--accent)" /> Storage & Build
                  </>
                }
                action={<DataTag kind="measured" />}
              />
              <div className="qc-metric-val">{top.storage.index_size_mb.toFixed(2)} MB</div>
              <div className="qc-metric-foot" style={{ marginTop: 4 }}>
                On-disk B-tree size (<span className="mono">pg_relation_size</span>)
              </div>
              <div
                style={{
                  marginTop: 22,
                  paddingTop: 16,
                  borderTop: "1px solid var(--border)",
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: 8,
                  flexWrap: "wrap",
                }}
              >
                <div>
                  <div style={{ fontSize: 12, color: "var(--text-muted)" }}>Build Time</div>
                  <div
                    className="mono"
                    style={{ fontSize: 22, fontWeight: 700, whiteSpace: "nowrap" }}
                  >
                    {top.storage.build_seconds.toFixed(2)} s
                  </div>
                </div>
                {top.hypo_cost_reduction_pct !== null && (
                  <div style={{ textAlign: "right" }}>
                    <DataTag kind="estimated" label="HypoPG drop" />
                    <div className="mono" style={{ fontSize: 19, fontWeight: 700, marginTop: 4 }}>
                      {top.hypo_cost_reduction_pct.toFixed(1)}%
                    </div>
                  </div>
                )}
              </div>
            </Card>

            <Card>
              <CardHeader
                title={
                  <>
                    <Zap size={15} color="var(--cyan)" /> Write Throughput
                  </>
                }
                action={<DataTag kind="measured" label="pgbench TPS" />}
              />
              <div className="qc-metric-val" style={{ color: writeInfo.color }}>
                {writeInfo.headline}
              </div>
              <div className="qc-metric-foot" style={{ marginTop: 4 }}>
                {writeInfo.sub}
              </div>
              {top.write.tps_before !== null && (
                <div
                  style={{
                    marginTop: 22,
                    paddingTop: 16,
                    borderTop: "1px solid var(--border)",
                    display: "flex",
                    flexDirection: "column",
                    gap: 8,
                    fontSize: 13,
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between" }}>
                    <span style={{ color: "var(--text-muted)" }}>Baseline TPS</span>
                    <strong className="mono">{top.write.tps_before.toFixed(1)}</strong>
                  </div>
                  <div style={{ display: "flex", justifyContent: "space-between" }}>
                    <span style={{ color: "var(--text-muted)" }}>With Index TPS</span>
                    <strong className="mono">{top.write.tps_after?.toFixed(1)}</strong>
                  </div>
                  <div style={{ display: "flex", justifyContent: "space-between" }}>
                    <span style={{ color: "var(--text-muted)" }}>Benchmark rigor</span>
                    <span className="mono">{writeRepsCfg}×{writeSecondsCfg}s</span>
                  </div>
                  {isShortWriteRun && (
                    <div
                      style={{
                        marginTop: 4,
                        fontSize: 11.5,
                        lineHeight: 1.4,
                        color: "var(--warning-text)",
                      }}
                    >
                      Short write run ({writeRepsCfg}×{writeSecondsCfg}s) can include TPS noise.
                      Use Rigorous (3×60s) for final decisions.
                    </div>
                  )}
                </div>
              )}
            </Card>
          </div>
        </>
      ) : (
        <Card>
          <CardHeader title="No recommended index" subtitle="Planner ignored or rejected all candidates" />
          <p style={{ margin: 0, color: "var(--text-secondary)" }}>
            {(() => {
              const uniqueReasons = Array.from(
                new Set(
                  candidates
                    .map((c) => c.recommendation?.reason || c.status_reason)
                    .filter((r): r is string => Boolean(r))
                )
              );
              if (uniqueReasons.length > 0) {
                return uniqueReasons.slice(0, 3).join(" ");
              }
              return "Review the candidate table below to see which options were pruned, ignored by the planner, or screened out.";
            })()}
          </p>
          {succeededJobs.length > 0 && !succeededJobs.some((j) => j.id === activeId) && (
            <div style={{ marginTop: 12 }}>
              <Button variant="secondary" size="sm" onClick={() => onSelectJob(succeededJobs[0].id)}>
                View latest completed run
              </Button>
            </div>
          )}
        </Card>
      )}

      <Card>
        <CardHeader
          title={`All Candidate Indexes (${candidates.length})`}
          subtitle="Click any row to audit raw benchmark runs and DDL"
        />
        <div className="qc-table-wrap">
          <table className="qc-table qc-table-compact">
            <thead>
              <tr>
                <th>Index Columns</th>
                <th>Verdict / Status</th>
                <th className="qc-num">HypoPG Est.</th>
                <th className="qc-num">Measured p50</th>
                <th className="qc-num">Size</th>
                <th className="qc-num">Write TPS Δ</th>
                <th>Reason</th>
              </tr>
            </thead>
            <tbody>
              {candidates.map((c) => {
                const oh = c.benchmark?.write_overhead_pct;
                const tpsDelta = oh != null ? `${-oh >= 0 ? "+" : ""}${(-oh).toFixed(1)}%` : "—";
                return (
                  <tr key={c.id} className="clickable" onClick={() => setSelectedCandidate(c)}>
                    <td className="mono" style={{ fontSize: 12 }}>
                      {c.table_name}(
                      {c.columns
                        .map((x) => `${x.name}${x.direction === "DESC" ? " DESC" : ""}`)
                        .join(", ")}
                      )
                    </td>
                    <td>
                      <Badge tone={verdictTone(c.recommendation?.verdict ?? c.status)}>
                        {(c.recommendation?.verdict ?? c.status).replace("_", " ")}
                      </Badge>
                    </td>
                    <td className="qc-num">
                      {c.hypo ? `${c.hypo.cost_reduction_pct.toFixed(1)}%` : "—"}
                    </td>
                    <td className="qc-num">
                      {c.recommendation ? `${c.recommendation.read_gain_pct.toFixed(1)}%` : "—"}
                    </td>
                    <td className="qc-num">
                      {fmtBytes(c.benchmark?.index_size_bytes ?? c.hypo?.est_size_bytes)}
                    </td>
                    <td className="qc-num">{tpsDelta}</td>
                    <td style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      {c.recommendation?.reason || c.status_reason || "—"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>

      {(baselinePlan || winnerPlan) && (
        <CollapsibleSection
          title="Execution Plan Comparison"
          summary={
            baselinePlan && winnerPlan
              ? `cost ${baselinePlan.total_cost.toFixed(0)} → ${winnerPlan.exec_ms?.toFixed(2) ?? "?"} ms actual`
              : undefined
          }
          defaultOpen={false}
        >
          <div className="qc-plan-grid">
            {baselinePlan && (
              <Card>
                <CardHeader
                  title="Baseline Execution Plan"
                  action={
                    <DataTag kind="estimated" label={`cost ${baselinePlan.total_cost.toFixed(1)}`} />
                  }
                />
                <PlanTree planJson={baselinePlan.plan_json} mode="baseline" />
              </Card>
            )}
            {winnerPlan && (
              <Card>
                <CardHeader
                  title="Actual Plan (With Recommended Index)"
                  action={
                    <DataTag kind="measured" label={`${winnerPlan.exec_ms?.toFixed(2) ?? "?"} ms`} />
                  }
                />
                <PlanTree planJson={winnerPlan.plan_json} mode="actual" />
              </Card>
            )}
          </div>
        </CollapsibleSection>
      )}

      {(hypoVsActualData.length > 0 || scatterData.length > 0) && (
        <CollapsibleSection
          title="Diagnostic Charts"
          summary="HypoPG accuracy & read/write trade-off"
          defaultOpen={false}
        >
          <div className="qc-plan-grid">
            {hypoVsActualData.length > 0 && (
              <Card>
                <CardHeader
                  title="Hypothetical vs Actual Gain"
                  subtitle="Planner cost drop vs measured latency reduction"
                  action={<DataTag kind="estimated" label="Est vs Meas" />}
                />
                <div style={{ width: "100%", height: 250 }}>
                  <ResponsiveContainer>
                    <BarChart
                      data={hypoVsActualData}
                      margin={{ top: 14, right: 12, left: -4, bottom: 20 }}
                    >
                      <CartesianGrid strokeDasharray="3 3" vertical={false} />
                      <XAxis
                        dataKey="name"
                        tickFormatter={(v: string) => (v.length > 14 ? `${v.slice(0, 12)}…` : v)}
                        tickLine={false}
                        axisLine={false}
                      />
                      <YAxis unit="%" tickLine={false} axisLine={false} />
                      <Tooltip
                        contentStyle={{
                          background: "var(--surface-elevated)",
                          border: "1px solid var(--border)",
                          borderRadius: 8,
                          color: "var(--text)",
                          fontSize: 12,
                        }}
                      />
                      <Legend
                        verticalAlign="bottom"
                        wrapperStyle={{ fontSize: 11.5, paddingTop: 10 }}
                      />
                      <Bar dataKey="HypoPG Est. (%)" fill="var(--chart-series-1)" radius={[5, 5, 0, 0]} />
                      <Bar dataKey="Measured p50 (%)" fill="#10B981" radius={[5, 5, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </Card>
            )}

            {scatterData.length > 0 && (
              <Card>
                <CardHeader
                  title="Read Gain vs Write TPS Δ"
                  subtitle="Bubble size represents on-disk index size (MB)"
                  action={<DataTag kind="measured" label="Trade-off" />}
                />
                <div style={{ width: "100%", height: 250 }}>
                  <ResponsiveContainer>
                    <ScatterChart margin={{ top: 10, right: 16, left: -12, bottom: 8 }}>
                      <CartesianGrid strokeDasharray="3 3" />
                      <XAxis type="number" dataKey="readGain" name="Read Gain" unit="%" />
                      <YAxis type="number" dataKey="writeTpsDelta" name="Write TPS Δ" unit="%" />
                      <ZAxis type="number" dataKey="sizeMb" range={[80, 420]} name="Index MB" />
                      <Tooltip
                        contentStyle={{
                          background: "var(--surface-elevated)",
                          border: "1px solid var(--border)",
                          borderRadius: 8,
                          color: "var(--text)",
                          fontSize: 12,
                        }}
                      />
                      <Scatter name="Candidates" data={scatterData} fill="var(--chart-series-1)" />
                    </ScatterChart>
                  </ResponsiveContainer>
                </div>
              </Card>
            )}
          </div>
        </CollapsibleSection>
      )}

      {job?.environment && (
        <CollapsibleSection
          title="Environment & Reproducibility"
          summary={`PG ${job.environment.pg_version.split(" ")[0]} · ${job.environment.dataset_mode} · seed ${job.environment.random_seed}`}
          defaultOpen={false}
        >
          <div className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
            PG {job.environment.pg_version} · dataset: {job.environment.dataset_mode}
            {job.environment.sample_pct ? ` (${job.environment.sample_pct}%)` : ""} · limits:{" "}
            {JSON.stringify(job.environment.container_limits)} · seed: {job.environment.random_seed}
          </div>
          <div
            style={{
              fontSize: 12,
              color: "var(--text-subtle)",
              fontStyle: "italic",
              marginTop: 6,
            }}
          >
            Illustrative of this workload; production results depend on data distribution, caching,
            and hardware.
          </div>
        </CollapsibleSection>
      )}

      <Modal
        open={Boolean(selectedCandidate)}
        drawer
        title={
          selectedCandidate
            ? `Audit: ${selectedCandidate.table_name}(${selectedCandidate.columns.map((x) => x.name).join(", ")})`
            : "Candidate Detail"
        }
        onClose={() => setSelectedCandidate(null)}
      >
        {selectedCandidate && (
          <div className="qc-stack">
            <CodeBlock code={`${selectedCandidate.ddl};`} label="Candidate DDL" />

            {selectedCandidate.benchmark && (
              <div className="qc-grid-2">
                <Card>
                  <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>p50 Before → After</div>
                  <div className="mono" style={{ fontSize: 17, fontWeight: 700, marginTop: 4 }}>
                    {selectedCandidate.benchmark.p50_before_ms.toFixed(2)} →{" "}
                    {selectedCandidate.benchmark.p50_ms.toFixed(2)} ms
                  </div>
                </Card>
                <Card>
                  <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>Build Time / Size</div>
                  <div className="mono" style={{ fontSize: 17, fontWeight: 700, marginTop: 4 }}>
                    {(selectedCandidate.benchmark.build_ms / 1000).toFixed(2)} s ·{" "}
                    {fmtBytes(selectedCandidate.benchmark.index_size_bytes)}
                  </div>
                </Card>
              </div>
            )}

            {selectedCandidate.runs.length > 0 && (
              <>
                <div>
                  <strong style={{ fontSize: 13 }}>Measured Read Run Distribution</strong>
                  <div style={{ width: "100%", height: 200, marginTop: 8 }}>
                    <ResponsiveContainer>
                      <BarChart data={selectedCandidate.runs.filter((r) => r.kind === "read")}>
                        <CartesianGrid strokeDasharray="3 3" vertical={false} />
                        <XAxis dataKey="run_no" />
                        <YAxis unit="ms" />
                        <Tooltip
                          contentStyle={{
                            background: "var(--surface-elevated)",
                            border: "1px solid var(--border)",
                            borderRadius: 8,
                            color: "var(--text)",
                            fontSize: 12,
                          }}
                        />
                        <Bar dataKey="value" name="Latency (ms)" fill="var(--chart-series-1)" radius={[4, 4, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </div>

                <div className="qc-table-wrap">
                  <table className="qc-table">
                    <thead>
                      <tr>
                        <th>Kind</th>
                        <th className="qc-num">Run</th>
                        <th className="qc-num">Value</th>
                        <th>Cache</th>
                      </tr>
                    </thead>
                    <tbody>
                      {selectedCandidate.runs.map((r, i) => (
                        <tr key={i}>
                          <td>{r.kind}</td>
                          <td className="qc-num">{r.run_no}</td>
                          <td className="qc-num">
                            {r.value} {r.unit}
                          </td>
                          <td>{r.cache_mode}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
}
