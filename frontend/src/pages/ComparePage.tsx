import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowRightLeft, ScanSearch } from "lucide-react";

import { api } from "../api/client";
import type { AnalysisJob, RecommendationOut } from "../api/types";
import { CodeBlock } from "../components/ui/CodeBlock";
import { Badge, Button, Card, CardHeader, EmptyState } from "../components/ui/Primitives";

function CompareSummary({
  label,
  job,
  recs,
}: {
  label: string;
  job?: AnalysisJob;
  recs: RecommendationOut[];
}) {
  const top = recs[0];
  if (!job) {
    return (
      <Card>
        <div style={{ color: "var(--text-muted)", fontSize: 13 }}>Select a run to compare.</div>
      </Card>
    );
  }
  const oh = top?.write.overhead_pct;
  const tpsDelta = oh != null ? `${-oh >= 0 ? "+" : ""}${(-oh).toFixed(1)}% TPS` : "n/a";

  return (
    <Card>
      <CardHeader
        title={label}
        subtitle={`${new Date(job.created_at).toLocaleString()}`}
        action={
          top ? (
            <Badge
              tone={
                top.verdict === "recommended"
                  ? "success"
                  : top.verdict === "optional"
                    ? "warning"
                    : "neutral"
              }
            >
              {top.verdict.replace("_", " ")}
            </Badge>
          ) : (
            <Badge tone="neutral">No verdict</Badge>
          )
        }
      />
      <div className="qc-stack" style={{ gap: 12 }}>
        <CodeBlock code={job.sql_text} label="Query SQL" />
        <div className="qc-kv-row">
          <span>Net score</span>
          <strong className="mono">{top ? top.net_score.toFixed(3) : "—"}</strong>
        </div>
        <div className="qc-kv-row">
          <span>p50 Latency</span>
          <strong className="mono">
            {top ? `${top.read.p50_before_ms} → ${top.read.p50_after_ms} ms (-${top.read.reduction_pct.toFixed(1)}%)` : "—"}
          </strong>
        </div>
        <div className="qc-kv-row">
          <span>p95 Latency</span>
          <strong className="mono">
            {top ? `${top.read.p95_before_ms} → ${top.read.p95_after_ms} ms` : "—"}
          </strong>
        </div>
        <div className="qc-kv-row">
          <span>Index Size / Build</span>
          <strong className="mono">
            {top ? `${top.storage.index_size_mb.toFixed(2)} MB · ${top.storage.build_seconds.toFixed(2)} s` : "—"}
          </strong>
        </div>
        <div className="qc-kv-row">
          <span>Write Throughput Δ</span>
          <strong className="mono">{tpsDelta}</strong>
        </div>
        <div className="qc-kv-row">
          <span>Environment</span>
          <span className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
            {job.environment
              ? `PG ${job.environment.pg_version.split(" ")[0]} · ${job.environment.dataset_mode} · seed ${job.environment.random_seed}`
              : "—"}
          </span>
        </div>
        {top && <CodeBlock code={`${top.ddl};`} label="Recommended DDL" />}
      </div>
    </Card>
  );
}

export function ComparePage({ onNewAnalysis }: { onNewAnalysis: () => void }) {
  const listQuery = useQuery({ queryKey: ["analyses"], queryFn: api.listAnalyses });
  const succeeded = (listQuery.data ?? []).filter((j) => j.status === "succeeded");

  const [leftId, setLeftId] = useState<string>("");
  const [rightId, setRightId] = useState<string>("");

  useEffect(() => {
    if (!leftId && succeeded[0]) setLeftId(succeeded[0].id);
    if (!rightId && succeeded[1]) setRightId(succeeded[1].id);
  }, [succeeded, leftId, rightId]);

  const leftRecs = useQuery({
    queryKey: ["recommendations", leftId],
    queryFn: () => api.getRecommendations(leftId),
    enabled: Boolean(leftId),
  });
  const rightRecs = useQuery({
    queryKey: ["recommendations", rightId],
    queryFn: () => api.getRecommendations(rightId),
    enabled: Boolean(rightId),
  });

  if (succeeded.length < 2) {
    return (
      <div className="qc-stack">
        <div className="qc-page-header">
          <div>
            <h1 className="qc-page-title">Compare Analyses</h1>
            <p className="qc-page-desc">
              Compare two completed sandbox runs side by side to track performance changes over
              time (FR-28).
            </p>
          </div>
        </div>
        <EmptyState
          icon={ArrowRightLeft}
          title="Need at least two completed runs"
          description="Run two analyses in QueryCoach to compare their latency gains, write throughput, storage size, and recommended DDL side by side."
          action={
            <Button variant="primary" onClick={onNewAnalysis}>
              <ScanSearch size={15} /> Start New Analysis
            </Button>
          }
        />
      </div>
    );
  }

  const leftJob = succeeded.find((j) => j.id === leftId);
  const rightJob = succeeded.find((j) => j.id === rightId);

  return (
    <div className="qc-stack">
      <div className="qc-page-header">
        <div>
          <h1 className="qc-page-title">Compare Analyses</h1>
          <p className="qc-page-desc">
            Side-by-side comparison of latency, storage, write throughput, and recommended DDL
            across historical runs.
          </p>
        </div>
      </div>

      <Card>
        <div className="qc-grid-2">
          <div className="qc-field" style={{ marginBottom: 0 }}>
            <label className="qc-label" htmlFor="cmp-left">Run A (Baseline)</label>
            <select
              id="cmp-left"
              className="qc-select"
              value={leftId}
              onChange={(e) => setLeftId(e.target.value)}
            >
              {succeeded.map((j) => (
                <option key={j.id} value={j.id}>
                  {new Date(j.created_at).toLocaleString()} · [{j.top_verdict ?? "done"}]{" "}
                  {j.sql_text.slice(0, 32)}…
                </option>
              ))}
            </select>
          </div>
          <div className="qc-field" style={{ marginBottom: 0 }}>
            <label className="qc-label" htmlFor="cmp-right">Run B (Comparison)</label>
            <select
              id="cmp-right"
              className="qc-select"
              value={rightId}
              onChange={(e) => setRightId(e.target.value)}
            >
              {succeeded.map((j) => (
                <option key={j.id} value={j.id}>
                  {new Date(j.created_at).toLocaleString()} · [{j.top_verdict ?? "done"}]{" "}
                  {j.sql_text.slice(0, 32)}…
                </option>
              ))}
            </select>
          </div>
        </div>
      </Card>

      <div className="qc-plan-grid">
        <CompareSummary label="Run A" job={leftJob} recs={leftRecs.data ?? []} />
        <CompareSummary label="Run B" job={rightJob} recs={rightRecs.data ?? []} />
      </div>
    </div>
  );
}
