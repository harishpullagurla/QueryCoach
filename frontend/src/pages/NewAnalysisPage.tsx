import { useMemo, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { CircleX, Database, Play, Plus, ShieldCheck, Sparkles, Trash2, Wand2 } from "lucide-react";

import { api } from "../api/client";
import { CodeBlock } from "../components/ui/CodeBlock";
import { Badge, Button, Card, CardHeader, EmptyState } from "../components/ui/Primitives";
import { useToast } from "../components/ui/Toast";
import { loadAnalysisDefaults } from "../lib/preferences";

const PRESETS = [
  {
    id: "S1",
    label: "S1 Filter + Sort",
    desc: "Composite equality + DESC sort + LIMIT",
    sql: "SELECT * FROM orders WHERE customer_id = 105 ORDER BY created_at DESC LIMIT 20",
  },
  {
    id: "S2",
    label: "S2 Equality",
    desc: "Single high-selectivity lookup",
    sql: "SELECT * FROM customers WHERE email = 'user_500@example.com'",
  },
  {
    id: "S3",
    label: "S3 Date Range",
    desc: "Narrow BETWEEN filter",
    sql: "SELECT * FROM orders WHERE created_at BETWEEN '2025-01-01 00:00:00+00' AND '2025-01-15 00:00:00+00'",
  },
  {
    id: "S4",
    label: "S4 Join FK",
    desc: "Unindexed child foreign key",
    sql: "SELECT o.id, o.total_cents, oi.quantity FROM orders o JOIN order_items oi ON oi.order_id = o.id WHERE o.customer_id = 105",
  },
  {
    id: "S5",
    label: "S5 Low Selectivity",
    desc: "90% rows match — expect no index",
    sql: "SELECT * FROM orders WHERE status = 'paid'",
  },
];

interface PlaceholderInfo {
  index: number;
  hint: string;
}

interface PlaceholderOccurrence extends PlaceholderInfo {
  start: number;
  end: number;
}

function skipQuoted(sql: string, start: number, quote: "'" | '"', escapeBackslash = false): number {
  let i = start + 1;
  while (i < sql.length) {
    if (escapeBackslash && sql[i] === "\\") {
      i += 2;
      continue;
    }
    if (sql[i] === quote) {
      if (sql[i + 1] === quote) {
        i += 2;
        continue;
      }
      return i + 1;
    }
    i += 1;
  }
  return sql.length;
}

function scanPlaceholders(sql: string): PlaceholderOccurrence[] {
  const occurrences: PlaceholderOccurrence[] = [];
  let i = 0;
  while (i < sql.length) {
    if (sql[i] === "'" || sql[i] === '"') {
      const quote = sql[i] as "'" | '"';
      const escapeString =
        quote === "'" &&
        /[eE]/.test(sql[i - 1] ?? "") &&
        !/[a-zA-Z0-9_$]/.test(sql[i - 2] ?? "");
      i = skipQuoted(sql, i, quote, escapeString);
      continue;
    }
    if (sql.startsWith("--", i)) {
      const newline = sql.indexOf("\n", i + 2);
      i = newline < 0 ? sql.length : newline + 1;
      continue;
    }
    if (sql.startsWith("/*", i)) {
      let depth = 1;
      i += 2;
      while (i < sql.length && depth > 0) {
        if (sql.startsWith("/*", i)) {
          depth += 1;
          i += 2;
        } else if (sql.startsWith("*/", i)) {
          depth -= 1;
          i += 2;
        } else {
          i += 1;
        }
      }
      continue;
    }
    if (sql[i] === "$") {
      const dollarQuote = /^\$(?:[a-zA-Z_][a-zA-Z0-9_]*)?\$/.exec(sql.slice(i))?.[0];
      if (dollarQuote) {
        const close = sql.indexOf(dollarQuote, i + dollarQuote.length);
        i = close < 0 ? sql.length : close + dollarQuote.length;
        continue;
      }
      const match = /^\$(\d+)\b/.exec(sql.slice(i));
      if (match) {
        const prefix = sql.slice(Math.max(0, i - 120), i);
        const hintMatch = /(?:([a-zA-Z_][a-zA-Z0-9_.]*)\s*(?:=|!=|<>|<=|>=|<|>|LIKE|ILIKE|IN)\s*|\b(LIMIT|OFFSET)\s+)$/i.exec(prefix);
        occurrences.push({
          index: Number(match[1]),
          hint: hintMatch?.[1] || hintMatch?.[2] || "",
          start: i,
          end: i + match[0].length,
        });
        i += match[0].length;
        continue;
      }
    }
    i += 1;
  }
  return occurrences;
}

function detectPlaceholders(sql: string): PlaceholderInfo[] {
  const found = new Map<number, string>();
  for (const occurrence of scanPlaceholders(sql)) {
    const previousHint = found.get(occurrence.index);
    if (previousHint === undefined || (!previousHint && occurrence.hint)) {
      found.set(occurrence.index, occurrence.hint);
    }
  }
  return Array.from(found.entries())
    .sort((a, b) => a[0] - b[0])
    .map(([index, hint]) => ({ index, hint }));
}

function inlinePlaceholders(sql: string, values: Record<number, string>): string {
  let output = "";
  let cursor = 0;
  for (const occurrence of scanPlaceholders(sql)) {
    output += sql.slice(cursor, occurrence.start);
    const raw = values[occurrence.index];
    output += raw !== undefined && raw.trim() ? formatSqlLiteral(raw) : sql.slice(occurrence.start, occurrence.end);
    cursor = occurrence.end;
  }
  return output + sql.slice(cursor);
}

function parseParamValue(raw: string): string | number | boolean {
  const trimmed = raw.trim();
  if (/^-?\d+$/.test(trimmed)) return Number.parseInt(trimmed, 10);
  if (/^-?\d+\.\d+$/.test(trimmed)) return Number.parseFloat(trimmed);
  if (trimmed.toLowerCase() === "true") return true;
  if (trimmed.toLowerCase() === "false") return false;
  return trimmed.replace(/^'|'$/g, "");
}

function formatSqlLiteral(raw: string): string {
  const val = parseParamValue(raw);
  if (typeof val === "number" || typeof val === "boolean") return String(val);
  return `'${val.replace(/'/g, "''")}'`;
}

export function NewAnalysisPage({
  connectionId,
  initialSql,
  initialFingerprintId,
  onStarted,
  onGoConnections,
}: {
  connectionId: string | null;
  initialSql?: string;
  initialFingerprintId?: string | null;
  onStarted: (jobId: string) => void;
  onGoConnections: () => void;
}) {
  const toast = useToast();
  const [sql, setSql] = useState(
    initialSql || "SELECT * FROM orders WHERE customer_id = 105 ORDER BY created_at DESC LIMIT 20"
  );
  const [paramSets, setParamSets] = useState<Record<number, string>[]>([{}]);
  const [defaults] = useState(() => loadAnalysisDefaults());
  const [datasetMode, setDatasetMode] = useState<"full" | "sampled">(defaults.dataset_mode);
  const [samplePct, setSamplePct] = useState(defaults.sample_pct);
  const [runs, setRuns] = useState(defaults.runs);
  const [warmup, setWarmup] = useState(defaults.warmup);
  const [shortlistSize, setShortlistSize] = useState(defaults.shortlist_size);
  const [writeBenchmark, setWriteBenchmark] = useState(defaults.write_benchmark);
  const [writeSeconds, setWriteSeconds] = useState(defaults.write_seconds);
  const [writeReps, setWriteReps] = useState(defaults.write_reps);
  const [writeRatioPct, setWriteRatioPct] = useState(defaults.write_ratio_pct);
  const [err, setErr] = useState<string | null>(null);

  const placeholders = useMemo(() => detectPlaceholders(sql), [sql]);
  const maxPlaceholder = placeholders.length ? placeholders[placeholders.length - 1].index : 0;
  const missingParams = placeholders.filter((p) =>
    paramSets.some((set) => !(set[p.index] ?? "").trim())
  );

  const handleInlineParams = () => {
    const firstSet = paramSets[0] ?? {};
    const firstMissing = placeholders.filter((p) => !(firstSet[p.index] ?? "").trim());
    if (firstMissing.length > 0) {
      setErr("Fill in all values in Set 1 before inlining them into SQL.");
      return;
    }
    const inlined = inlinePlaceholders(sql, firstSet);
    setSql(inlined);
    setParamSets([{}]);
    setErr(null);
    toast.push("Replaced placeholders with Set 1 literal values.", "success");
  };

  const applyProfile = (profile: "quick" | "standard" | "rigorous") => {
    if (profile === "quick") {
      setRuns(20);
      setWarmup(3);
      setWriteBenchmark(true);
      setWriteSeconds(10);
      setWriteReps(1);
    } else if (profile === "standard") {
      setRuns(30);
      setWarmup(5);
      setWriteBenchmark(true);
      setWriteSeconds(30);
      setWriteReps(2);
    } else {
      setRuns(50);
      setWarmup(5);
      setWriteBenchmark(true);
      setWriteSeconds(60);
      setWriteReps(3);
    }
  };

  const startMutation = useMutation({
    mutationFn: () => {
      const encodedSets =
        maxPlaceholder > 0
          ? paramSets.map((set) =>
              Array.from({ length: maxPlaceholder }, (_, i) =>
                parseParamValue(set[i + 1] ?? "")
              )
            )
          : undefined;
      return api.startAnalysis({
        connection_id: connectionId!,
        fingerprint_id: initialFingerprintId ?? null,
        sql,
        params: encodedSets?.[0],
        param_sets: encodedSets,
        options: {
          dataset_mode: datasetMode,
          sample_pct: samplePct,
          runs,
          warmup,
          shortlist_size: shortlistSize,
          write_benchmark: writeBenchmark,
          write_seconds: writeSeconds,
          write_clients: 4,
          write_reps: writeReps,
          write_ratio: Math.min(1, Math.max(0, writeRatioPct / 100)),
        },
      });
    },
    onSuccess: (res) => {
      toast.push("Analysis job queued — streaming live progress.", "success");
      onStarted(res.id);
    },
    onError: (e: Error) => setErr(e.message),
  });

  if (!connectionId) {
    return (
      <EmptyState
        icon={Database}
        title="Connect a database first"
        description="Register a read-only PostgreSQL database on Connections before launching an analysis."
        action={
          <Button variant="primary" onClick={onGoConnections}>
            Go to Connections
          </Button>
        }
      />
    );
  }

  return (
    <div className="qc-stack">
      <div className="qc-page-header">
        <div>
          <h1 className="qc-page-title">New Analysis</h1>
          <p className="qc-page-desc">
            Submit a single read-only <span className="mono">SELECT</span> query to screen with
            HypoPG and prove real latency, storage, and write overhead in an isolated sandbox.
          </p>
        </div>
      </div>

      <div className="qc-wizard">
        <div className="qc-wizard-step">
          <div className="qc-wizard-num">1</div>
          <div>
            <div style={{ fontWeight: 600, fontSize: 13 }}>Select Query</div>
            <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>Paste SQL or choose preset</div>
          </div>
        </div>
        <div className="qc-wizard-step">
          <div className="qc-wizard-num">2</div>
          <div>
            <div style={{ fontWeight: 600, fontSize: 13 }}>Configure Sandbox</div>
            <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>Dataset copy & benchmarks</div>
          </div>
        </div>
        <div className="qc-wizard-step">
          <div className="qc-wizard-num">3</div>
          <div>
            <div style={{ fontWeight: 600, fontSize: 13 }}>Launch & Prove</div>
            <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>Live SSE progress & verdict</div>
          </div>
        </div>
      </div>

      {err && (
        <div className="qc-alert qc-alert-error">
          <CircleX size={16} style={{ flexShrink: 0, marginTop: 2 }} />
          <div>{err}</div>
        </div>
      )}

      <div className="qc-split">
        <Card>
          <CardHeader
            title={
              <>
                <Sparkles size={15} color="var(--accent)" /> Query Input
              </>
            }
            subtitle="Single read-only SELECT only — mutations and multi-statement SQL are rejected"
            action={<Badge tone="success"><ShieldCheck size={12} /> Safe</Badge>}
          />

          <div style={{ display: "flex", flexWrap: "wrap", gap: 7, marginBottom: 14 }}>
            {PRESETS.map((p) => (
              <button
                key={p.id}
                type="button"
                className={`qc-chip ${sql.trim() === p.sql ? "active" : ""}`}
                title={p.desc}
                onClick={() => {
                  setSql(p.sql);
                  setParamSets([{}]);
                  setErr(null);
                }}
              >
                {p.label}
              </button>
            ))}
          </div>

          <div className="qc-field">
            <label className="qc-label" htmlFor="sql-editor">SQL Statement</label>
            <textarea
              id="sql-editor"
              className="qc-textarea"
              value={sql}
              onChange={(e) => {
                setSql(e.target.value);
                setErr(null);
              }}
              placeholder="SELECT * FROM orders WHERE customer_id = 105 ORDER BY created_at DESC LIMIT 20"
            />
          </div>

          {placeholders.length > 0 && (
            <div
              style={{
                border: "1px solid var(--warning-border)",
                background: "var(--warning-soft)",
                borderRadius: "var(--r-md)",
                padding: 14,
                marginBottom: 14,
              }}
            >
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: 8,
                  flexWrap: "wrap",
                  marginBottom: 10,
                }}
              >
                <div>
                  <strong style={{ fontSize: 13, color: "var(--warning-text)" }}>
                    Representative parameter values ({placeholders.length} placeholder
                    {placeholders.length > 1 ? "s" : ""} · {paramSets.length} set
                    {paramSets.length > 1 ? "s" : ""})
                  </strong>
                  <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                    Add multiple value sets (e.g. hot vs cold customer IDs or different date
                    windows) so measured runs rotate across realistic skew.
                  </div>
                </div>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  <Button
                    variant="secondary"
                    size="sm"
                    type="button"
                    onClick={() => setParamSets((prev) => [...prev, {}])}
                    disabled={paramSets.length >= 10}
                  >
                    <Plus size={13} /> Add value set
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    type="button"
                    onClick={handleInlineParams}
                    disabled={placeholders.some((p) => !((paramSets[0] ?? {})[p.index] ?? "").trim())}
                  >
                    <Wand2 size={13} /> Inline Set 1
                  </Button>
                </div>
              </div>
              <div className="qc-stack" style={{ gap: 10 }}>
                {paramSets.map((set, setIdx) => (
                  <div
                    key={setIdx}
                    style={{
                      padding: 10,
                      borderRadius: "var(--r-sm)",
                      background: "var(--surface)",
                      border: "1px solid var(--border)",
                    }}
                  >
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        marginBottom: 8,
                        fontSize: 11.5,
                        fontWeight: 600,
                        color: "var(--text-muted)",
                      }}
                    >
                      <span>Value Set {setIdx + 1}</span>
                      {paramSets.length > 1 && (
                        <Button
                          variant="ghost"
                          size="sm"
                          type="button"
                          onClick={() =>
                            setParamSets((prev) => prev.filter((_, idx) => idx !== setIdx))
                          }
                          aria-label={`Remove value set ${setIdx + 1}`}
                        >
                          <Trash2 size={12} /> Remove
                        </Button>
                      )}
                    </div>
                    <div className="qc-grid-2">
                      {placeholders.map((p) => (
                        <div key={p.index} className="qc-field" style={{ marginBottom: 0 }}>
                          <label className="qc-label mono" htmlFor={`param-${setIdx}-${p.index}`}>
                            ${p.index}
                            {p.hint ? ` (${p.hint})` : ""}
                          </label>
                          <input
                            id={`param-${setIdx}-${p.index}`}
                            className="qc-input mono"
                            placeholder={
                              p.hint.toUpperCase() === "LIMIT"
                                ? "e.g. 20"
                                : p.hint.toLowerCase().includes("email")
                                  ? "e.g. user_500@example.com"
                                  : "e.g. 105"
                            }
                            value={set[p.index] ?? ""}
                            onChange={(e) => {
                              const value = e.target.value;
                              setParamSets((prev) =>
                                prev.map((row, idx) =>
                                  idx === setIdx ? { ...row, [p.index]: value } : row
                                )
                              );
                              setErr(null);
                            }}
                          />
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {sql.trim() && <CodeBlock code={sql.trim()} label="Preview (SQL)" copyable={false} />}
        </Card>

        <Card>
          <CardHeader
            title="Sandbox & Benchmark Configuration"
            subtitle="Tune accuracy vs runtime for this verification run"
          />

          <div className="qc-field">
            <label className="qc-label" htmlFor="ds-mode">Sandbox Dataset Mode</label>
            <select
              id="ds-mode"
              className="qc-select"
              value={datasetMode}
              onChange={(e) => setDatasetMode(e.target.value as "full" | "sampled")}
            >
              <option value="full">Full copy — exact planner selectivity</option>
              <option value="sampled">Sampled copy — faster on very large databases</option>
            </select>
          </div>

          {datasetMode === "sampled" && (
            <div className="qc-field">
              <label className="qc-label" htmlFor="sample-pct">Sample Percentage (%)</label>
              <input
                id="sample-pct"
                className="qc-input mono"
                type="number"
                min={1}
                max={100}
                value={samplePct}
                onChange={(e) => setSamplePct(Number(e.target.value))}
              />
            </div>
          )}

          <div className="qc-grid-2">
            <div className="qc-field">
              <label className="qc-label" htmlFor="runs">Measured Read Runs</label>
              <input
                id="runs"
                className="qc-input mono"
                type="number"
                min={5}
                max={200}
                value={runs}
                onChange={(e) => setRuns(Number(e.target.value))}
              />
            </div>
            <div className="qc-field">
              <label className="qc-label" htmlFor="warmup">Warm-up Runs</label>
              <input
                id="warmup"
                className="qc-input mono"
                type="number"
                min={0}
                max={50}
                value={warmup}
                onChange={(e) => setWarmup(Number(e.target.value))}
              />
            </div>
          </div>

          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 14 }}>
            <button
              type="button"
              className={`qc-chip ${writeSeconds === 10 && writeReps === 1 ? "active" : ""}`}
              onClick={() => applyProfile("quick")}
              title="Fast local verification (1x10s write benchmark)"
            >
              Quick (1×10s)
            </button>
            <button
              type="button"
              className={`qc-chip ${writeSeconds === 30 && writeReps === 2 ? "active" : ""}`}
              onClick={() => applyProfile("standard")}
              title="Balanced accuracy (2x30s write benchmark)"
            >
              Standard (2×30s)
            </button>
            <button
              type="button"
              className={`qc-chip ${writeSeconds === 60 && writeReps === 3 ? "active" : ""}`}
              onClick={() => applyProfile("rigorous")}
              title="Matches documentation spec (3x60s write benchmark)"
            >
              Rigorous (3×60s)
            </button>
          </div>

          <div className="qc-grid-2">
            <div className="qc-field">
              <label className="qc-label" htmlFor="shortlist">Shortlist Size</label>
              <input
                id="shortlist"
                className="qc-input mono"
                type="number"
                min={1}
                max={10}
                value={shortlistSize}
                onChange={(e) => setShortlistSize(Number(e.target.value))}
              />
              <p className="qc-help">Max real index builds</p>
            </div>
            <div className="qc-field">
              <label className="qc-label" htmlFor="write-ratio">Workload Write Share (%)</label>
              <input
                id="write-ratio"
                className="qc-input mono"
                type="number"
                min={0}
                max={100}
                value={writeRatioPct}
                onChange={(e) => setWriteRatioPct(Number(e.target.value))}
              />
              <p className="qc-help">Read-heavy ~5–10% · Write-heavy ~60–80%</p>
            </div>
          </div>

          <div className="qc-grid-2">
            <div className="qc-field">
              <label className="qc-label" htmlFor="write-sec">Write Test Duration (s)</label>
              <input
                id="write-sec"
                className="qc-input mono"
                type="number"
                min={5}
                max={120}
                disabled={!writeBenchmark}
                value={writeSeconds}
                onChange={(e) => setWriteSeconds(Number(e.target.value))}
              />
            </div>
            <div className="qc-field">
              <label className="qc-label" htmlFor="write-reps">Write Repetitions</label>
              <input
                id="write-reps"
                className="qc-input mono"
                type="number"
                min={1}
                max={5}
                disabled={!writeBenchmark}
                value={writeReps}
                onChange={(e) => setWriteReps(Number(e.target.value))}
              />
              <p className="qc-help">3×60s recommended for final checks</p>
            </div>
          </div>

          <label
            style={{
              display: "flex",
              alignItems: "flex-start",
              gap: 10,
              padding: "11px 12px",
              borderRadius: "var(--r-md)",
              background: "var(--bg-subtle)",
              border: "1px solid var(--border)",
              marginBottom: 18,
              cursor: "pointer",
              fontSize: 13,
            }}
          >
            <input
              type="checkbox"
              checked={writeBenchmark}
              onChange={(e) => setWriteBenchmark(e.target.checked)}
              style={{ marginTop: 3 }}
            />
            <div>
              <strong>Run pgbench write-overhead benchmark</strong>
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                Measures INSERT/UPDATE/DELETE TPS before and after building each index.
              </div>
            </div>
          </label>

          <Button
            variant="primary"
            style={{ width: "100%", padding: "11px 16px" }}
            disabled={startMutation.isPending || !sql.trim() || missingParams.length > 0}
            onClick={() => {
              setErr(null);
              if (missingParams.length > 0) {
                setErr(
                  `Provide representative values for ${missingParams
                    .map((p) => `$${p.index}`)
                    .join(", ")} before launching.`
                );
                return;
              }
              startMutation.mutate();
            }}
          >
            <Play size={15} />
            {missingParams.length > 0
              ? `Enter ${missingParams.map((p) => `$${p.index}`).join(", ")} to Launch`
              : startMutation.isPending
                ? "Queueing analysis..."
                : "Start Sandbox Analysis"}
          </Button>
        </Card>
      </div>
    </div>
  );
}
