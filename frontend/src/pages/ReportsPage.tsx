import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowRightLeft, Download, Eye, FileText, Search } from "lucide-react";

import { api } from "../api/client";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  MetricCard,
  Skeleton,
} from "../components/ui/Primitives";
import { useToast } from "../components/ui/Toast";

function fmtDuration(start?: string | null, end?: string | null): string {
  if (!start || !end) return "—";
  const sec = Math.max(0, (new Date(end).getTime() - new Date(start).getTime()) / 1000);
  if (sec >= 60) return `${Math.floor(sec / 60)}m ${Math.round(sec % 60)}s`;
  return `${sec.toFixed(1)}s`;
}

export function ReportsPage({
  onOpenJob,
  onNewAnalysis,
  onCompare,
}: {
  onOpenJob: (jobId: string, status: string) => void;
  onNewAnalysis: () => void;
  onCompare?: () => void;
}) {
  const toast = useToast();
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");

  const analysesQuery = useQuery({
    queryKey: ["analyses"],
    queryFn: api.listAnalyses,
    refetchInterval: 5000,
  });

  const allJobs = analysesQuery.data ?? [];
  const filtered = allJobs.filter((j) => {
    if (statusFilter !== "all" && j.status !== statusFilter) return false;
    if (search.trim() && !j.sql_text.toLowerCase().includes(search.toLowerCase())) return false;
    return true;
  });

  const succeeded = allJobs.filter((j) => j.status === "succeeded").length;
  const recommended = allJobs.filter((j) => j.top_verdict === "recommended").length;
  const active = allJobs.filter((j) => j.status === "running" || j.status === "queued").length;

  const handleDownload = async (id: string) => {
    try {
      await api.downloadReport(id);
      toast.push("Markdown report exported.", "success");
    } catch (err) {
      toast.push((err as Error).message, "error");
    }
  };

  return (
    <div className="qc-stack">
      <div className="qc-page-header">
        <div>
          <h1 className="qc-page-title">Reports & History</h1>
          <p className="qc-page-desc">
            Search past sandbox analyses, compare verdicts over time, and export shareable Markdown
            reports.
          </p>
        </div>
        {onCompare && (
          <div className="qc-header-actions">
            <Button variant="secondary" onClick={onCompare}>
              <ArrowRightLeft size={14} /> Compare Runs
            </Button>
          </div>
        )}
      </div>

      <div className="qc-grid-4">
        <MetricCard
          label="Total Runs"
          value={analysesQuery.isLoading ? "—" : allJobs.length}
          icon={FileText}
          tone="indigo"
        />
        <MetricCard
          label="Succeeded"
          value={analysesQuery.isLoading ? "—" : succeeded}
          icon={FileText}
          tone="success"
        />
        <MetricCard
          label="Recommended"
          value={analysesQuery.isLoading ? "—" : recommended}
          icon={FileText}
          tone="cyan"
        />
        <MetricCard
          label="Active Now"
          value={analysesQuery.isLoading ? "—" : active}
          icon={FileText}
          tone="warning"
        />
      </div>

      <Card>
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: 12,
            marginBottom: 14,
          }}
        >
          <div className="qc-input-wrap" style={{ flex: 1, minWidth: 220, maxWidth: 420 }}>
            <Search size={15} className="qc-input-icon" />
            <input
              className="qc-input has-left"
              placeholder="Filter analyses by SQL text..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            {["all", "succeeded", "running", "failed", "cancelled"].map((st) => (
              <button
                key={st}
                type="button"
                className={`qc-chip ${statusFilter === st ? "active" : ""}`}
                onClick={() => setStatusFilter(st)}
                style={{ textTransform: "capitalize" }}
              >
                {st}
              </button>
            ))}
          </div>
        </div>

        {analysesQuery.isLoading ? (
          <div className="qc-stack">
            <Skeleton height={44} />
            <Skeleton height={44} />
          </div>
        ) : filtered.length === 0 ? (
          <EmptyState
            icon={FileText}
            title={allJobs.length === 0 ? "No analyses run yet" : "No matching analyses"}
            description={
              allJobs.length === 0
                ? "Launch an analysis to generate reproducible reports and performance history."
                : "Adjust your search or status filter to view past runs."
            }
            action={
              allJobs.length === 0 ? (
                <Button variant="primary" size="sm" onClick={onNewAnalysis}>
                  New Analysis
                </Button>
              ) : undefined
            }
          />
        ) : (
          <div className="qc-table-wrap">
            <table className="qc-table">
              <thead>
                <tr>
                  <th>Query</th>
                  <th>Status</th>
                  <th>Verdict</th>
                  <th className="qc-num">Duration</th>
                  <th>Created</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((j) => (
                  <tr key={j.id}>
                    <td
                      className="mono"
                      style={{
                        fontSize: 12,
                        maxWidth: 400,
                        whiteSpace: "nowrap",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                      }}
                    >
                      {j.sql_text}
                    </td>
                    <td>
                      <Badge
                        tone={
                          j.status === "succeeded"
                            ? "success"
                            : j.status === "failed"
                              ? "danger"
                              : j.status === "cancelled"
                                ? "warning"
                                : "indigo"
                        }
                      >
                        {j.status}
                      </Badge>
                    </td>
                    <td>
                      {j.top_verdict ? (
                        <Badge
                          tone={
                            j.top_verdict === "recommended"
                              ? "success"
                              : j.top_verdict === "optional"
                                ? "warning"
                                : "neutral"
                          }
                        >
                          {j.top_verdict.replace("_", " ")}
                        </Badge>
                      ) : (
                        <span style={{ color: "var(--text-subtle)" }}>—</span>
                      )}
                    </td>
                    <td className="qc-num">{fmtDuration(j.started_at, j.finished_at)}</td>
                    <td style={{ fontSize: 12, color: "var(--text-muted)", whiteSpace: "nowrap" }}>
                      {new Date(j.created_at).toLocaleString()}
                    </td>
                    <td>
                      <div style={{ display: "flex", gap: 6 }}>
                        <Button
                          variant="secondary"
                          size="sm"
                          onClick={() => onOpenJob(j.id, j.status)}
                        >
                          <Eye size={12} /> Open
                        </Button>
                        {j.status === "succeeded" && (
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => void handleDownload(j.id)}
                          >
                            <Download size={12} /> MD
                          </Button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
