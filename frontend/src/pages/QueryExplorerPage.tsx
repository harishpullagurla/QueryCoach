import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Code2, Database, Play, RefreshCw, Search } from "lucide-react";
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { api } from "../api/client";
import type { QueryFingerprint } from "../api/types";
import { PlanTree } from "../components/PlanTree";
import { CodeBlock } from "../components/ui/CodeBlock";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  DataTag,
  EmptyState,
  Skeleton,
} from "../components/ui/Primitives";
import { useToast } from "../components/ui/Toast";

export function QueryExplorerPage({
  connectionId,
  onAnalyzeFingerprint,
  onGoConnections,
}: {
  connectionId: string | null;
  onAnalyzeFingerprint: (fp: QueryFingerprint) => void;
  onGoConnections: () => void;
}) {
  const qc = useQueryClient();
  const toast = useToast();
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<"impact_pct" | "total_ms" | "mean_ms" | "calls">("impact_pct");
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const queriesQuery = useQuery({
    queryKey: ["queries", connectionId, search, sort],
    queryFn: () => api.listQueries(connectionId!, { search, sort, order: "desc", limit: 50 }),
    enabled: Boolean(connectionId),
  });

  const items = queriesQuery.data?.items ?? [];
  const activeId = selectedId ?? items[0]?.id ?? null;

  const detailQuery = useQuery({
    queryKey: ["query-detail", activeId],
    queryFn: () => api.getQueryDetail(activeId!),
    enabled: Boolean(activeId),
  });

  const collectMutation = useMutation({
    mutationFn: () => api.collectQueries(connectionId!),
    onSuccess: (res) => {
      toast.push(`Collected ${res.collected} query fingerprints.`, "success");
      void qc.invalidateQueries({ queryKey: ["queries", connectionId] });
    },
    onError: (err: Error) => toast.push(err.message, "error"),
  });

  if (!connectionId) {
    return (
      <EmptyState
        icon={Database}
        title="No database selected"
        description="Connect a PostgreSQL database first to explore ranked query fingerprints from pg_stat_statements."
        action={
          <Button variant="primary" onClick={onGoConnections}>
            Go to Connections
          </Button>
        }
      />
    );
  }

  const paretoData = items.slice(0, 8).map((q, idx) => ({
    label: `Q${idx + 1}`,
    impact_pct: q.impact_pct,
    sql: q.normalized_sql.slice(0, 70),
  }));

  const detail = detailQuery.data?.query;
  const hitTotal = detail ? detail.shared_blks_hit + detail.shared_blks_read : 0;
  const cacheHitPct = hitTotal > 0 ? (detail!.shared_blks_hit / hitTotal) * 100 : null;

  return (
    <div className="qc-stack">
      <div className="qc-page-header">
        <div>
          <h1 className="qc-page-title">Query Explorer</h1>
          <p className="qc-page-desc">
            Inspect normalized <span className="mono">pg_stat_statements</span> fingerprints,
            buffer cache hit ratios, and baseline execution plans.
          </p>
        </div>
        <div className="qc-header-actions">
          <Button
            variant="primary"
            disabled={collectMutation.isPending}
            onClick={() => collectMutation.mutate()}
          >
            <RefreshCw size={14} /> {collectMutation.isPending ? "Collecting..." : "Collect Queries"}
          </Button>
        </div>
      </div>

      {paretoData.length > 0 && (
        <Card>
          <CardHeader
            title="Workload Impact Distribution"
            subtitle="Percentage of total execution time across top normalized queries"
            action={<DataTag kind="measured" label="pg_stat_statements" />}
          />
          <div style={{ width: "100%", height: 185 }}>
            <ResponsiveContainer>
              <BarChart data={paretoData} margin={{ top: 4, right: 12, left: -12, bottom: 0 }}>
                <XAxis dataKey="label" tickLine={false} axisLine={false} />
                <YAxis unit="%" tickLine={false} axisLine={false} />
                <Tooltip
                  contentStyle={{
                    background: "var(--surface-elevated)",
                    border: "1px solid var(--border)",
                    borderRadius: 8,
                    color: "var(--text)",
                    fontSize: 12,
                  }}
                  formatter={(v) => [`${Number(v ?? 0).toFixed(2)}%`, "Impact"]}
                  labelFormatter={(_, payload) => payload?.[0]?.payload?.sql ?? ""}
                />
                <Bar dataKey="impact_pct" radius={[6, 6, 0, 0]}>
                  {paretoData.map((_, i) => (
                    <Cell key={i} fill={i === 0 ? "var(--chart-series-1)" : i < 3 ? "var(--chart-series-2)" : "var(--chart-series-3)"} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>
      )}

      <div className="qc-split">
        <Card>
          <div style={{ display: "flex", gap: 10, marginBottom: 14, flexWrap: "wrap" }}>
            <div className="qc-input-wrap" style={{ flex: 1, minWidth: 220 }}>
              <Search size={15} className="qc-input-icon" />
              <input
                className="qc-input has-left"
                placeholder="Search SQL or fingerprint hash..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
            <select
              className="qc-select"
              style={{ maxWidth: 190 }}
              value={sort}
              onChange={(e) => setSort(e.target.value as typeof sort)}
            >
              <option value="impact_pct">Sort: Impact %</option>
              <option value="total_ms">Sort: Total ms</option>
              <option value="mean_ms">Sort: Mean ms</option>
              <option value="calls">Sort: Calls</option>
            </select>
          </div>

          {queriesQuery.isLoading ? (
            <div className="qc-stack">
              <Skeleton height={42} />
              <Skeleton height={42} />
              <Skeleton height={42} />
            </div>
          ) : items.length === 0 ? (
            <EmptyState
              icon={Code2}
              title="No queries collected yet"
              description="Click Collect Queries to pull normalized workload statistics from pg_stat_statements."
              action={
                <Button variant="primary" size="sm" onClick={() => collectMutation.mutate()}>
                  Collect Queries
                </Button>
              }
            />
          ) : (
            <div className="qc-table-wrap">
              <table className="qc-table">
                <thead>
                  <tr>
                    <th>Normalized Query</th>
                    <th className="qc-num">Calls</th>
                    <th className="qc-num">Mean</th>
                    <th className="qc-num">Impact</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((q) => (
                    <tr
                      key={q.id}
                      className={`clickable ${q.id === activeId ? "selected" : ""}`}
                      onClick={() => setSelectedId(q.id)}
                    >
                      <td>
                        <div
                          className="mono"
                          style={{
                            fontSize: 12,
                            maxWidth: 360,
                            whiteSpace: "nowrap",
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                          }}
                        >
                          {q.normalized_sql}
                        </div>
                        <div className="mono" style={{ fontSize: 10.5, color: "var(--text-subtle)" }}>
                          #{q.fingerprint.slice(0, 12)} · {q.total_ms.toFixed(1)} ms total
                        </div>
                      </td>
                      <td className="qc-num">{q.calls.toLocaleString()}</td>
                      <td className="qc-num">{q.mean_ms.toFixed(2)} ms</td>
                      <td className="qc-num">
                        <Badge
                          tone={
                            q.impact_pct >= 25
                              ? "danger"
                              : q.impact_pct >= 10
                                ? "warning"
                                : "neutral"
                          }
                        >
                          {q.impact_pct.toFixed(1)}%
                        </Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card>
          <CardHeader
            title="Query Inspector"
            subtitle={detail ? `Fingerprint #${detail.fingerprint.slice(0, 16)}` : "Select a query"}
            action={
              detail && (
                <Button variant="primary" size="sm" onClick={() => onAnalyzeFingerprint(detail)}>
                  <Play size={12} /> Analyse
                </Button>
              )
            }
          />
          {!detail ? (
            <div style={{ fontSize: 13, color: "var(--text-muted)", padding: "12px 0" }}>
              Select any query row on the left to inspect its normalized SQL, execution metrics,
              buffer cache hit ratio, and baseline plan.
            </div>
          ) : (
            <div className="qc-stack">
              <CodeBlock code={detail.normalized_sql} label="Normalized SQL" />

              <div className="qc-grid-3">
                <div
                  style={{
                    padding: "10px 12px",
                    borderRadius: "var(--r-md)",
                    background: "var(--bg-subtle)",
                    border: "1px solid var(--border)",
                  }}
                >
                  <div style={{ fontSize: 11, color: "var(--text-muted)" }}>Calls</div>
                  <div className="mono" style={{ fontSize: 16, fontWeight: 700 }}>
                    {detail.calls.toLocaleString()}
                  </div>
                </div>
                <div
                  style={{
                    padding: "10px 12px",
                    borderRadius: "var(--r-md)",
                    background: "var(--bg-subtle)",
                    border: "1px solid var(--border)",
                  }}
                >
                  <div style={{ fontSize: 11, color: "var(--text-muted)" }}>Mean / Max</div>
                  <div className="mono" style={{ fontSize: 14, fontWeight: 700 }}>
                    {detail.mean_ms.toFixed(1)} / {detail.max_ms.toFixed(1)} ms
                  </div>
                </div>
                <div
                  style={{
                    padding: "10px 12px",
                    borderRadius: "var(--r-md)",
                    background: "var(--bg-subtle)",
                    border: "1px solid var(--border)",
                  }}
                >
                  <div style={{ fontSize: 11, color: "var(--text-muted)" }}>Buffer Hit</div>
                  <div className="mono" style={{ fontSize: 16, fontWeight: 700 }}>
                    {cacheHitPct !== null ? `${cacheHitPct.toFixed(1)}%` : "n/a"}
                  </div>
                </div>
              </div>

              {detailQuery.data?.latest_plan ? (
                <div>
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      marginBottom: 8,
                    }}
                  >
                    <strong style={{ fontSize: 13 }}>Latest Baseline Plan</strong>
                    <DataTag kind="estimated" />
                  </div>
                  <PlanTree planJson={detailQuery.data.latest_plan.plan_json} mode="baseline" />
                  {detailQuery.data.latest_plan.findings.length > 0 && (
                    <div style={{ marginTop: 12 }}>
                      {detailQuery.data.latest_plan.findings.map((f) => (
                        <div key={f.id} className="qc-alert qc-alert-warning" style={{ marginBottom: 8 }}>
                          <div>
                            <strong style={{ textTransform: "capitalize" }}>
                              {f.type.replace(/_/g, " ")}
                            </strong>{" "}
                            <span className="mono" style={{ fontSize: 11 }}>
                              ({f.node_path})
                            </span>
                            <div>{f.message}</div>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ) : (
                <div className="qc-alert qc-alert-info" style={{ marginBottom: 0 }}>
                  <div>
                    No execution plan captured yet for this fingerprint. Click{" "}
                    <strong>Analyse</strong> to run HypoPG screening and sandbox benchmarking.
                  </div>
                </div>
              )}
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
