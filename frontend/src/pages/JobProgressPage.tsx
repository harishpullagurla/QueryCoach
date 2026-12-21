import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, ArrowRight, CircleX, RefreshCw, RotateCcw, StopCircle } from "lucide-react";

import { api } from "../api/client";
import type { JobEvent } from "../api/types";
import { CodeBlock } from "../components/ui/CodeBlock";
import { Badge, Button, Card, CardHeader, EmptyState, Skeleton } from "../components/ui/Primitives";
import { useToast } from "../components/ui/Toast";

const STAGES = [
  "collect",
  "plan",
  "candidates",
  "hypothetical",
  "sandbox_setup",
  "benchmark_read",
  "benchmark_write",
  "score",
  "cleanup",
];

function fmtDuration(start?: string | null, end?: string | null): string {
  if (!start) return "—";
  const s = new Date(start).getTime();
  const e = end ? new Date(end).getTime() : Date.now();
  const sec = Math.max(0, (e - s) / 1000);
  if (sec >= 60) return `${Math.floor(sec / 60)}m ${Math.round(sec % 60)}s`;
  return `${sec.toFixed(1)}s`;
}

export function JobProgressPage({
  jobId,
  onSelectJob,
  onOpenRecommendation,
  onRetry,
}: {
  jobId: string | null;
  onSelectJob: (id: string) => void;
  onOpenRecommendation: (jobId: string) => void;
  onRetry: (sql: string) => void;
}) {
  const qc = useQueryClient();
  const toast = useToast();
  const [events, setEvents] = useState<JobEvent[]>([]);
  const [sseActive, setSseActive] = useState(false);

  const listQuery = useQuery({
    queryKey: ["analyses"],
    queryFn: api.listAnalyses,
    refetchInterval: 4000,
  });

  const activeId = jobId ?? listQuery.data?.[0]?.id ?? null;

  const jobQuery = useQuery({
    queryKey: ["analysis", activeId],
    queryFn: () => api.getAnalysis(activeId!),
    enabled: Boolean(activeId),
    refetchInterval: (q) => {
      const s = q.state.data?.status;
      return s === "succeeded" || s === "failed" || s === "cancelled" ? false : 1500;
    },
  });

  const cancelMutation = useMutation({
    mutationFn: () => api.cancelAnalysis(activeId!),
    onSuccess: () => {
      toast.push("Cancellation requested.", "info");
      void qc.invalidateQueries({ queryKey: ["analysis", activeId] });
    },
  });

  useEffect(() => {
    if (!activeId) return;
    setEvents([]);
    const controller = new AbortController();

    async function connectSSE() {
      try {
        const apiKey = window.localStorage.getItem("qc_api_key") || "";
        const res = await fetch(api.eventsUrl(activeId!), {
          headers: apiKey ? { "X-API-Key": apiKey } : undefined,
          signal: controller.signal,
        });
        if (!res.ok || !res.body) return;
        setSseActive(true);
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const parts = buffer.split("\n\n");
          buffer = parts.pop() || "";
          for (const block of parts) {
            const dataLine = block.split("\n").find((l) => l.startsWith("data: "));
            if (!dataLine) continue;
            try {
              const payload = JSON.parse(dataLine.slice(6)) as JobEvent;
              if (payload.message) {
                setEvents((prev) =>
                  prev.some((p) => p.id && payload.id && p.id === payload.id)
                    ? prev
                    : [...prev, payload]
                );
              }
              void qc.invalidateQueries({ queryKey: ["analysis", activeId] });
            } catch {
              // ignore heartbeats
            }
          }
        }
      } catch {
        setSseActive(false);
      }
    }

    void connectSSE();
    return () => controller.abort();
  }, [activeId, qc]);

  if (!jobId && listQuery.isLoading) {
    return (
      <div className="qc-stack">
        <div className="qc-page-header">
          <div>
            <h1 className="qc-page-title">Job Progress</h1>
            <p className="qc-page-desc">
              Real-time pipeline monitoring with durable Server-Sent Events and automatic polling
              fallback.
            </p>
          </div>
        </div>
        <Card>
          <div className="qc-stack">
            <Skeleton height={24} width="35%" />
            <Skeleton height={12} />
            <Skeleton height={68} />
          </div>
        </Card>
      </div>
    );
  }

  if (!activeId) {
    return (
      <EmptyState
        icon={Activity}
        title="No analysis jobs yet"
        description="Launch a new analysis to watch its 9-stage sandbox pipeline and live SSE event log."
      />
    );
  }

  const job = jobQuery.data;
  const jobs = listQuery.data ?? [];
  const stageIdx = job?.stage ? STAGES.indexOf(job.stage) : -1;
  const isTerminal =
    job?.status === "succeeded" || job?.status === "failed" || job?.status === "cancelled";

  return (
    <div className="qc-stack">
      <div className="qc-page-header">
        <div>
          <h1 className="qc-page-title">Job Progress</h1>
          <p className="qc-page-desc">
            Real-time pipeline monitoring with durable Server-Sent Events and automatic polling
            fallback.
          </p>
        </div>
        <div className="qc-header-actions">
          {jobs.length > 0 && (
            <select
              className="qc-select"
              style={{ width: 260 }}
              value={activeId}
              onChange={(e) => onSelectJob(e.target.value)}
              aria-label="Select analysis job"
            >
              {jobs.map((j) => (
                <option key={j.id} value={j.id}>
                  [{j.status}] {j.sql_text.slice(0, 38)}…
                </option>
              ))}
            </select>
          )}
          <Button
            variant="secondary"
            size="icon"
            title="Refresh"
            onClick={() => void qc.invalidateQueries({ queryKey: ["analysis", activeId] })}
          >
            <RefreshCw size={14} />
          </Button>
          {!isTerminal && (
            <Button variant="danger" onClick={() => cancelMutation.mutate()}>
              <StopCircle size={14} /> Cancel
            </Button>
          )}
          {job?.status === "failed" && (
            <Button variant="secondary" onClick={() => onRetry(job.sql_text)}>
              <RotateCcw size={14} /> Retry
            </Button>
          )}
          {job?.status === "succeeded" && (
            <Button variant="primary" onClick={() => onOpenRecommendation(job.id)}>
              View Recommendation <ArrowRight size={14} />
            </Button>
          )}
        </div>
      </div>

      {job?.error && (
        <div className="qc-alert qc-alert-error">
          <CircleX size={16} style={{ flexShrink: 0, marginTop: 2 }} />
          <div>
            <strong>Failed at stage {job.stage ?? "init"}:</strong> {job.error}
          </div>
        </div>
      )}

      <Card>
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
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <Badge
              tone={
                job?.status === "succeeded"
                  ? "success"
                  : job?.status === "failed"
                    ? "danger"
                    : job?.status === "cancelled"
                      ? "warning"
                      : "indigo"
              }
            >
              <span
                className={`qc-dot ${
                  job?.status === "running"
                    ? "pulse ok"
                    : job?.status === "succeeded"
                      ? "ok"
                      : job?.status === "failed"
                        ? "error"
                        : "warn"
                }`}
              />
              {job?.status ?? "loading"}
            </Badge>
            <Badge tone={sseActive ? "cyan" : "neutral"}>
              {sseActive ? "SSE Live" : "Polling"}
            </Badge>
            <span className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
              Duration: {fmtDuration(job?.started_at, job?.finished_at)}
            </span>
          </div>
          <span className="mono" style={{ fontSize: 15, fontWeight: 700 }}>
            {job?.progress_pct ?? 0}%
          </span>
        </div>

        <div className="qc-progress-track">
          <div className="qc-progress-fill" style={{ width: `${job?.progress_pct ?? 0}%` }} />
        </div>

        <div className="qc-timeline">
          {STAGES.map((st, idx) => {
            const state =
              job?.status === "succeeded" || idx < stageIdx
                ? "done"
                : idx === stageIdx
                  ? job?.status === "failed"
                    ? "failed"
                    : "active"
                  : "";
            const timing = job?.stage_timings?.[st];
            const isBenchTotal =
              timing === undefined &&
              st === "benchmark_read" &&
              job?.stage_timings?.["benchmark"] !== undefined;
            return (
              <div key={st} className={`qc-stage ${state}`}>
                <span className="qc-stage-name">{st.replace("_", " ")}</span>
                <span className="qc-stage-time">
                  {timing !== undefined
                    ? `${timing.toFixed(2)}s`
                    : isBenchTotal
                      ? `${job!.stage_timings["benchmark"].toFixed(1)}s*`
                      : state === "active"
                        ? "running"
                        : "done" === state
                          ? "ok"
                          : "—"}
                </span>
              </div>
            );
          })}
        </div>
      </Card>

      <div className="qc-split">
        <Card>
          <CardHeader
            title={`Structured Event Stream (${events.length})`}
            subtitle={`Job ID: ${activeId}`}
          />
          {events.length === 0 ? (
            <div style={{ fontSize: 13, color: "var(--text-muted)", padding: "12px 0" }}>
              Waiting for worker events…
            </div>
          ) : (
            <div
              className="qc-code-shell"
              style={{ maxHeight: 360, overflowY: "auto", padding: "10px 12px" }}
            >
              {events.map((ev, i) => (
                <div
                  key={ev.id ?? i}
                  className="mono"
                  style={{ fontSize: 12, lineHeight: 1.7, color: "var(--code-text)" }}
                >
                  <span style={{ color: "var(--text-muted)" }}>
                    [{new Date(ev.created_at).toLocaleTimeString()}]
                  </span>{" "}
                  <span style={{ color: "var(--accent-text)" }}>[{ev.stage ?? "init"}]</span>{" "}
                  <span style={{ color: "var(--cyan-text)" }}>{String(ev.progress_pct).padStart(3, " ")}%</span>{" "}
                  <span
                    style={{
                      color:
                        ev.level === "error"
                          ? "var(--danger-text)"
                          : ev.level === "warning"
                            ? "var(--warning-text)"
                            : "var(--code-text)",
                    }}
                  >
                    {ev.message}
                  </span>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card>
          <CardHeader title="Query Under Analysis" subtitle="Read-only target execution" />
          <CodeBlock code={job?.sql_text ?? ""} label="SQL" />
        </Card>
      </div>
    </div>
  );
}
