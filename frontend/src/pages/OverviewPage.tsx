import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  ArrowRight,
  Code2,
  Database,
  Plus,
  ScanSearch,
  Sparkles,
} from "lucide-react";
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { api } from "../api/client";
import type { Screen } from "../components/ui/Sidebar";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  DataTag,
  EmptyState,
  MetricCard,
  Skeleton,
} from "../components/ui/Primitives";

export function OverviewPage({
  activeConnectionId,
  onNavigate,
  onOpenJob,
}: {
  activeConnectionId: string | null;
  onNavigate: (s: Screen) => void;
  onOpenJob: (jobId: string, status: string) => void;
}) {
  const connsQuery = useQuery({ queryKey: ["connections"], queryFn: api.listConnections });
  const analysesQuery = useQuery({
    queryKey: ["analyses"],
    queryFn: api.listAnalyses,
    refetchInterval: 5000,
  });
  const queriesQuery = useQuery({
    queryKey: ["queries", activeConnectionId, "", "impact_pct"],
    queryFn: () =>
      api.listQueries(activeConnectionId!, { sort: "impact_pct", order: "desc", limit: 8 }),
    enabled: Boolean(activeConnectionId),
  });

  const conns = connsQuery.data ?? [];
  const jobs = analysesQuery.data ?? [];
  const topQueries = queriesQuery.data?.items ?? [];
  const totalQueries = queriesQuery.data?.total ?? 0;

  const readyConns = conns.filter((c) => c.status === "ready").length;
  const activeJobs = jobs.filter((j) => j.status === "queued" || j.status === "running").length;
  const recommendedCount = jobs.filter((j) => j.top_verdict === "recommended").length;
  const succeededCount = jobs.filter((j) => j.status === "succeeded").length;

  const chartData = topQueries.slice(0, 6).map((q, idx) => ({
    label: `Q${idx + 1}`,
    impact_pct: q.impact_pct,
    sql: q.normalized_sql.slice(0, 64),
  }));

  return (
    <div className="qc-stack">
      <div className="qc-card-hero">
        <div className="qc-page-header" style={{ marginBottom: 0 }}>
          <div>
            <Badge tone="indigo">PostgreSQL Performance Advisor</Badge>
            <h1 className="qc-page-title" style={{ marginTop: 10 }}>
              Prove index wins before touching production
            </h1>
            <p className="qc-page-desc">
              Inspect real <span className="mono">pg_stat_statements</span> workloads, screen
              candidate B-trees with HypoPG, and verify latency, storage, and write overhead in
              isolated Docker sandboxes.
            </p>
          </div>
          <div className="qc-header-actions">
            <Button variant="secondary" onClick={() => onNavigate("connections")}>
              <Database size={15} /> Databases
            </Button>
            <Button variant="primary" onClick={() => onNavigate("new-analysis")}>
              <ScanSearch size={15} /> New Analysis
            </Button>
          </div>
        </div>
      </div>

      <div className="qc-grid-4">
        <MetricCard
          label="Registered Databases"
          value={connsQuery.isLoading ? "—" : conns.length}
          foot={`${readyConns} ready · read-only verified`}
          icon={Database}
          tone="indigo"
        />
        <MetricCard
          label="Collected Queries"
          value={
            connsQuery.isLoading || (activeConnectionId && queriesQuery.isLoading)
              ? "…"
              : totalQueries
          }
          foot={activeConnectionId ? "From active database" : "Connect a database"}
          icon={Code2}
          tone="cyan"
        />
        <MetricCard
          label="Analyses Run"
          value={analysesQuery.isLoading ? "—" : jobs.length}
          foot={`${succeededCount} succeeded · ${activeJobs} active`}
          icon={Activity}
          tone="warning"
        />
        <MetricCard
          label="Recommended Indexes"
          value={analysesQuery.isLoading ? "—" : recommendedCount}
          foot="Sandbox-validated winners"
          icon={Sparkles}
          tone="success"
        />
      </div>

      {conns.length === 0 && !connsQuery.isLoading ? (
        <EmptyState
          icon={Database}
          title="Connect your first PostgreSQL database"
          description="Register a read-only PostgreSQL target to run preflight checks, collect slow queries, and launch sandbox-verified index benchmarks."
          action={
            <Button variant="primary" onClick={() => onNavigate("connections")}>
              <Plus size={15} /> Add Database
            </Button>
          }
        />
      ) : (
        <div className="qc-split">
          <Card>
            <CardHeader
              title="Recent Analyses"
              subtitle="Latest pipeline runs stored in your app database"
              action={
                <Button variant="ghost" size="sm" onClick={() => onNavigate("reports")}>
                  View all <ArrowRight size={13} />
                </Button>
              }
            />
            {analysesQuery.isLoading ? (
              <div className="qc-stack">
                <Skeleton height={34} />
                <Skeleton height={34} />
              </div>
            ) : jobs.length === 0 ? (
              <EmptyState
                icon={ScanSearch}
                title="No analyses yet"
                description="Pick a query from Query Explorer or paste a SELECT statement to get measured index proof."
                action={
                  <Button variant="primary" size="sm" onClick={() => onNavigate("new-analysis")}>
                    Start first analysis
                  </Button>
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
                      <th>Time</th>
                    </tr>
                  </thead>
                  <tbody>
                    {jobs.slice(0, 6).map((j) => (
                      <tr
                        key={j.id}
                        className="clickable"
                        onClick={() => onOpenJob(j.id, j.status)}
                      >
                        <td
                          className="mono"
                          style={{
                            fontSize: 12,
                            maxWidth: 320,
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
                        <td style={{ fontSize: 12, color: "var(--text-muted)", whiteSpace: "nowrap" }}>
                          {new Date(j.created_at).toLocaleTimeString([], {
                            hour: "2-digit",
                            minute: "2-digit",
                          })}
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
              title="Top Query Impact"
              subtitle="Share of total database execution time"
              action={<DataTag kind="measured" label="pg_stat" />}
            />
            {connsQuery.isLoading || (activeConnectionId && queriesQuery.isLoading) ? (
              <div className="qc-stack">
                <Skeleton height={22} width="55%" />
                <Skeleton height={160} />
              </div>
            ) : chartData.length === 0 ? (
              <EmptyState
                icon={Code2}
                title="No query stats collected"
                description="Collect pg_stat_statements from your active database to surface the highest-impact queries."
                action={
                  <Button variant="secondary" size="sm" onClick={() => onNavigate("queries")}>
                    Open Query Explorer
                  </Button>
                }
              />
            ) : (
              <>
                <div style={{ width: "100%", height: 220 }}>
                  <ResponsiveContainer>
                    <BarChart data={chartData} margin={{ top: 8, right: 8, left: -12, bottom: 0 }}>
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
                        {chartData.map((_, i) => (
                          <Cell
                            key={i}
                            fill={i === 0 ? "var(--chart-series-1)" : i === 1 ? "var(--chart-series-2)" : "var(--chart-series-3)"}
                          />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
                <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 10 }}>
                  <Button variant="ghost" size="sm" onClick={() => onNavigate("queries")}>
                    Explore queries <ArrowRight size={13} />
                  </Button>
                </div>
              </>
            )}
          </Card>
        </div>
      )}

      {conns.length > 0 && (
        <Card>
          <CardHeader
            title="Database Health"
            subtitle="Registered target connections and preflight status"
            action={
              <Button variant="ghost" size="sm" onClick={() => onNavigate("connections")}>
                Manage <ArrowRight size={13} />
              </Button>
            }
          />
          <div className="qc-grid-3">
            {conns.slice(0, 6).map((c) => (
              <div
                key={c.id}
                style={{
                  border: "1px solid var(--border)",
                  borderRadius: "var(--r-md)",
                  padding: "12px 14px",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 10,
                  background: "var(--bg-subtle)",
                }}
              >
                <div style={{ minWidth: 0 }}>
                  <div
                    style={{
                      fontWeight: 600,
                      fontSize: 13.5,
                      whiteSpace: "nowrap",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                    }}
                  >
                    {c.name}
                  </div>
                  <div className="mono" style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
                    {c.dbname} · PG {c.pg_version?.split(" ")[0] ?? "?"}
                  </div>
                </div>
                <Badge tone={c.status === "ready" ? "success" : "danger"}>
                  <span className={`qc-dot ${c.status === "ready" ? "ok" : "error"}`} />
                  {c.status === "ready" ? "Connected" : "Issue"}
                </Badge>
              </div>
            ))}
          </div>
        </Card>
      )}
    </div>
  );
}
