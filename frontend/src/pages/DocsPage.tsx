import { BookOpen, CheckCircle2, Lock, ShieldCheck, Layers } from "lucide-react";

import { CodeBlock } from "../components/ui/CodeBlock";
import { Badge, Card, CardHeader } from "../components/ui/Primitives";

const PREPARE_ROLE_SQL = `-- 1. Enable pg_stat_statements (postgresql.conf: shared_preload_libraries = 'pg_stat_statements')
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- 2. Create a dedicated read-only role for QueryCoach
CREATE ROLE querycoach LOGIN PASSWORD 'replace-with-strong-password';
GRANT pg_read_all_stats TO querycoach; -- read all queries in pg_stat_statements
GRANT pg_read_all_data TO querycoach;  -- PG 14+: read table data for sandbox copy
ALTER ROLE querycoach SET default_transaction_read_only = on;
ALTER ROLE querycoach SET statement_timeout = '30s';

-- 3. Optional: install HypoPG on target (otherwise screening runs in sandbox)
CREATE EXTENSION IF NOT EXISTS hypopg;`;

const STAGES = [
  ["1. Collect", "Reads pg_stat_statements, normalizes literals to $1/$2, filters utility queries, and ranks by database time impact."],
  ["2. Plan", "Runs read-only EXPLAIN (FORMAT JSON) under a statement timeout and surfaces plain-language findings."],
  ["3. Candidates", "Parses the SQL AST with SQLGlot, ranks columns by pg_stats selectivity, builds composite B-trees, and prunes redundant prefixes."],
  ["4. Hypothetical", "Tests virtual in-memory HypoPG indexes with zero disk build and discards candidates under the improvement threshold."],
  ["5. Sandbox Setup", "Clones schema and data into an isolated, resource-capped Docker PostgreSQL container."],
  ["6. Benchmark Read", "Measures real warm/cold read query latency (p50/p95) before and after building each shortlisted index."],
  ["7. Benchmark Write", "Runs pgbench write workloads in the sandbox to measure write throughput (TPS) impact."],
  ["8. Score", "Combines read gain, write impact, and storage size into an auditable verdict with CREATE/DROP INDEX CONCURRENTLY DDL."],
  ["9. Cleanup", "Destroys the temporary sandbox container and volumes automatically (also guaranteed on failure or cancellation)."],
];

export function DocsPage() {
  return (
    <div className="qc-stack">
      <div className="qc-page-header">
        <div>
          <h1 className="qc-page-title">Setup & Safety Guide</h1>
          <p className="qc-page-desc">
            How to prepare a PostgreSQL target database safely, how QueryCoach verifies index
            recommendations, and production rollout best practices.
          </p>
        </div>
      </div>

      <Card>
        <CardHeader
          title={
            <>
              <BookOpen size={15} color="var(--accent)" /> Preparing a Target Database
            </>
          }
          subtitle="Run once as a PostgreSQL administrator on PostgreSQL 14–17"
          action={<Badge tone="indigo">PG 14–17</Badge>}
        />
        <CodeBlock code={PREPARE_ROLE_SQL} label="Setup SQL" />
      </Card>

      <div className="qc-grid-2">
        <Card>
          <CardHeader
            title={
              <>
                <ShieldCheck size={15} color="var(--success)" /> Safety Boundaries
              </>
            }
            subtitle="Defense in depth protecting production targets"
          />
          <div className="qc-stack" style={{ gap: 10, fontSize: 13 }}>
            <div style={{ display: "flex", gap: 9 }}>
              <CheckCircle2 size={16} color="var(--success)" style={{ flexShrink: 0, marginTop: 2 }} />
              <span><strong>Read-only enforcement:</strong> SQLGlot single-SELECT allow-list + <span className="mono">default_transaction_read_only = on</span> + <span className="mono">statement_timeout</span>.</span>
            </div>
            <div style={{ display: "flex", gap: 9 }}>
              <CheckCircle2 size={16} color="var(--success)" style={{ flexShrink: 0, marginTop: 2 }} />
              <span><strong>Sandbox isolation:</strong> All real <span className="mono">CREATE INDEX</span> builds and <span className="mono">pgbench</span> writes run strictly inside throwaway Docker containers destroyed in <span className="mono">finally</span> blocks.</span>
            </div>
            <div style={{ display: "flex", gap: 9 }}>
              <Lock size={16} color="var(--success)" style={{ flexShrink: 0, marginTop: 2 }} />
              <span><strong>Encrypted credentials:</strong> Target passwords are encrypted at rest with Fernet, write-only via the API, and automatically redacted from structured JSON logs.</span>
            </div>
          </div>
        </Card>

        <Card>
          <CardHeader
            title={
              <>
                <Layers size={15} color="var(--cyan)" /> Nine-Stage Pipeline
              </>
            }
            subtitle="Every recommendation traces back to stored measurements"
          />
          <div className="qc-stack" style={{ gap: 9, fontSize: 13 }}>
            {STAGES.map(([title, desc]) => (
              <div key={title}>
                <strong>{title}:</strong>{" "}
                <span style={{ color: "var(--text-muted)" }}>{desc}</span>
              </div>
            ))}
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader
          title="Production Rollout Checklist"
          subtitle="Always apply DDL manually during an appropriate window"
        />
        <div className="qc-grid-2" style={{ fontSize: 13, color: "var(--text-secondary)" }}>
          <div>1. Prefer <strong>full copy</strong> sandbox runs before approving critical indexes.</div>
          <div>2. Use longer write benchmarks (15–60s) on write-heavy tables to minimize TPS noise.</div>
          <div>3. Always run the generated <span className="mono">CREATE INDEX CONCURRENTLY</span> DDL.</div>
          <div>4. Keep the matching <span className="mono">DROP INDEX CONCURRENTLY</span> rollback handy.</div>
        </div>
      </Card>
    </div>
  );
}
