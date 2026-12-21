import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  CircleCheck,
  CircleX,
  Database,
  Eye,
  EyeOff,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Trash2,
} from "lucide-react";

import { api } from "../api/client";
import type { ConnectionRecord } from "../api/types";
import { CodeBlock } from "../components/ui/CodeBlock";
import { ConfirmDialog, Modal } from "../components/ui/Modal";
import { Badge, Button, Card, EmptyState, Skeleton } from "../components/ui/Primitives";
import { useToast } from "../components/ui/Toast";

export function ConnectionsPage({
  activeConnectionId,
  onSelectConnection,
  onGoQueries,
}: {
  activeConnectionId: string | null;
  onSelectConnection: (id: string) => void;
  onGoQueries: () => void;
}) {
  const qc = useQueryClient();
  const toast = useToast();
  const [modalOpen, setModalOpen] = useState(false);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ConnectionRecord | null>(null);

  const [name, setName] = useState("");
  const [host, setHost] = useState("");
  const [port, setPort] = useState(5432);
  const [dbname, setDbname] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [sslmode, setSslmode] = useState("prefer");
  const [showPassword, setShowPassword] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const connectionsQuery = useQuery({
    queryKey: ["connections"],
    queryFn: api.listConnections,
  });

  const fillDemo = () => {
    setName("Demo E-Commerce");
    setHost("demo-target");
    setPort(5432);
    setDbname("demo_ecommerce");
    setUsername("querycoach");
    setPassword("querycoach_demo_pass");
    setSslmode("disable");
    setFormError(null);
  };

  const resetForm = () => {
    setName("");
    setHost("");
    setPort(5432);
    setDbname("");
    setUsername("");
    setPassword("");
    setSslmode("prefer");
    setShowPassword(false);
    setFormError(null);
  };

  const addMutation = useMutation({
    mutationFn: () =>
      api.createConnection({ name, host, port: Number(port), dbname, username, password, sslmode }),
    onSuccess: (conn) => {
      toast.push(`Connected "${conn.name}" successfully.`, "success");
      onSelectConnection(conn.id);
      setModalOpen(false);
      resetForm();
      void qc.invalidateQueries({ queryKey: ["connections"] });
    },
    onError: (err: Error) => setFormError(err.message),
  });

  const preflightMutation = useMutation({
    mutationFn: (id: string) => api.rerunPreflight(id),
    onSuccess: (conn) => {
      toast.push(`Preflight updated for "${conn.name}".`, "success");
      void qc.invalidateQueries({ queryKey: ["connections"] });
    },
    onError: (err: Error) => toast.push(err.message, "error"),
  });

  const collectMutation = useMutation({
    mutationFn: (id: string) => api.collectQueries(id),
    onSuccess: (res) => {
      toast.push(`Collected ${res.collected} query fingerprints.`, "success");
      onSelectConnection(res.connection_id);
      void qc.invalidateQueries({ queryKey: ["queries", res.connection_id] });
      onGoQueries();
    },
    onError: (err: Error) => toast.push(err.message, "error"),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.deleteConnection(id),
    onSuccess: () => {
      toast.push("Database connection removed.", "info");
      setDeleteTarget(null);
      void qc.invalidateQueries({ queryKey: ["connections"] });
    },
    onError: (err: Error) => toast.push(err.message, "error"),
  });

  const connections = connectionsQuery.data ?? [];

  return (
    <div className="qc-stack">
      <div className="qc-page-header">
        <div>
          <h1 className="qc-page-title">Database Connections</h1>
          <p className="qc-page-desc">
            Register read-only PostgreSQL targets. Credentials are encrypted with Fernet at rest
            and never returned by the API.
          </p>
        </div>
        <div className="qc-header-actions">
          <Button
            variant="primary"
            onClick={() => {
              resetForm();
              setModalOpen(true);
            }}
          >
            <Plus size={15} /> Add Database
          </Button>
        </div>
      </div>

      {connectionsQuery.isLoading ? (
        <div className="qc-grid-2">
          <Card>
            <Skeleton height={24} width="60%" />
            <div style={{ height: 12 }} />
            <Skeleton height={16} />
            <div style={{ height: 8 }} />
            <Skeleton height={34} />
          </Card>
          <Card>
            <Skeleton height={24} width="50%" />
            <div style={{ height: 12 }} />
            <Skeleton height={16} />
            <div style={{ height: 8 }} />
            <Skeleton height={34} />
          </Card>
        </div>
      ) : connections.length === 0 ? (
        <EmptyState
          icon={Database}
          title="No databases connected"
          description="Add a PostgreSQL database with a read-only role to run preflight checks, inspect slow queries, and benchmark candidate indexes safely."
          action={
            <Button
              variant="primary"
              onClick={() => {
                fillDemo();
                setModalOpen(true);
              }}
            >
              <Plus size={15} /> Connect Demo Target
            </Button>
          }
        />
      ) : (
        <div className="qc-grid-2">
          {connections.map((conn) => {
            const isActive = conn.id === activeConnectionId;
            const isExpanded = expandedId === conn.id;
            const checks = conn.preflight?.checks ?? [];
            const testing = preflightMutation.isPending && preflightMutation.variables === conn.id;
            const collecting = collectMutation.isPending && collectMutation.variables === conn.id;

            return (
              <Card key={conn.id} interactive>
                <div
                  style={{
                    display: "flex",
                    alignItems: "flex-start",
                    justifyContent: "space-between",
                    gap: 12,
                    marginBottom: 14,
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", gap: 12, minWidth: 0 }}>
                    <div
                      className="qc-metric-icon indigo"
                      style={{ width: 40, height: 40, borderRadius: 11, flexShrink: 0 }}
                    >
                      <Database size={19} />
                    </div>
                    <div style={{ minWidth: 0 }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <strong style={{ fontSize: 15.5, letterSpacing: "-0.015em" }}>
                          {conn.name}
                        </strong>
                        {isActive && <Badge tone="indigo">Active</Badge>}
                      </div>
                      <div
                        className="mono"
                        title={`${conn.username}@${conn.host}:${conn.port}/${conn.dbname}`}
                        style={{
                          fontSize: 12,
                          color: "var(--text-muted)",
                          marginTop: 2,
                          whiteSpace: "nowrap",
                          overflow: "hidden",
                          textOverflow: "ellipsis",
                        }}
                      >
                        {conn.username}@{conn.host}:{conn.port}/{conn.dbname}
                      </div>
                    </div>
                  </div>
                  <Badge tone={testing ? "indigo" : conn.status === "ready" ? "success" : "danger"}>
                    <span
                      className={`qc-dot ${
                        testing ? "pulse warn" : conn.status === "ready" ? "ok" : "error"
                      }`}
                    />
                    {testing ? "Testing" : conn.status === "ready" ? "Connected" : "Disconnected"}
                  </Badge>
                </div>

                <div
                  style={{
                    display: "flex",
                    flexWrap: "wrap",
                    gap: 6,
                    padding: "10px 12px",
                    borderRadius: "var(--r-md)",
                    background: "var(--bg-subtle)",
                    border: "1px solid var(--border)",
                    marginBottom: 14,
                    fontSize: 12,
                    alignItems: "center",
                  }}
                >
                  <span className="mono" style={{ color: "var(--text-secondary)", marginRight: 4 }}>
                    PG {conn.pg_version?.split(" ")[0] ?? "?"} · SSL: {conn.sslmode}
                  </span>
                  {checks.map((c) => (
                    <Badge
                      key={c.name}
                      tone={c.passed ? "success" : c.severity === "error" ? "danger" : "warning"}
                    >
                      {c.name.replace(/_/g, " ")}
                    </Badge>
                  ))}
                </div>

                <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
                  <Button
                    variant="primary"
                    size="sm"
                    disabled={collecting}
                    onClick={() => collectMutation.mutate(conn.id)}
                  >
                    {collecting ? <Loader2 size={13} /> : <Search size={13} />}
                    {collecting ? "Collecting..." : "Collect Queries"}
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={testing}
                    onClick={() => preflightMutation.mutate(conn.id)}
                  >
                    <RefreshCw size={13} /> Run Preflight
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setExpandedId(isExpanded ? null : conn.id)}
                  >
                    {isExpanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                    Checklist
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    style={{ marginLeft: "auto", color: "var(--danger-text)" }}
                    onClick={() => setDeleteTarget(conn)}
                  >
                    <Trash2 size={13} /> Remove
                  </Button>
                </div>

                {isExpanded && checks.length > 0 && (
                  <div
                    style={{
                      marginTop: 14,
                      paddingTop: 14,
                      borderTop: "1px solid var(--border)",
                      display: "flex",
                      flexDirection: "column",
                      gap: 10,
                    }}
                  >
                    {checks.map((chk) => (
                      <div key={chk.name} style={{ display: "flex", gap: 10, fontSize: 12.5 }}>
                        {chk.passed ? (
                          <CircleCheck size={16} color="#10B981" style={{ flexShrink: 0, marginTop: 2 }} />
                        ) : chk.severity === "error" ? (
                          <CircleX size={16} color="#EF4444" style={{ flexShrink: 0, marginTop: 2 }} />
                        ) : (
                          <AlertTriangle size={16} color="#F59E0B" style={{ flexShrink: 0, marginTop: 2 }} />
                        )}
                        <div style={{ flex: 1, minWidth: 0 }}>
                          <div style={{ fontWeight: 600 }}>{chk.name.replace(/_/g, " ")}</div>
                          <div style={{ color: "var(--text-muted)", marginTop: 1 }}>{chk.detail}</div>
                          {chk.fix_hint && (
                            <div style={{ marginTop: 6 }}>
                              <CodeBlock code={chk.fix_hint} label="Remediation SQL" />
                            </div>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </Card>
            );
          })}
        </div>
      )}

      <Modal
        open={modalOpen}
        title="Add PostgreSQL Database"
        onClose={() => setModalOpen(false)}
        footer={
          <>
            <Button variant="ghost" type="button" onClick={fillDemo} style={{ marginRight: "auto" }}>
              Fill Demo Target
            </Button>
            <Button variant="secondary" type="button" onClick={() => setModalOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              type="submit"
              form="add-db-form"
              disabled={addMutation.isPending}
            >
              {addMutation.isPending ? "Testing connection..." : "Test & Connect"}
            </Button>
          </>
        }
      >
        <div className="qc-alert qc-alert-info" style={{ marginBottom: 16 }}>
          <ShieldCheck size={17} style={{ flexShrink: 0, marginTop: 1 }} />
          <div>
            QueryCoach only runs read-only queries and <span className="mono">EXPLAIN</span> on
            your target database. Real indexes are built strictly inside throwaway sandboxes.
          </div>
        </div>

        {formError && (
          <div className="qc-alert qc-alert-error">
            <CircleX size={16} style={{ flexShrink: 0, marginTop: 2 }} />
            <div>{formError}</div>
          </div>
        )}

        <form
          id="add-db-form"
          onSubmit={(e) => {
            e.preventDefault();
            setFormError(null);
            if (!name.trim() || !host.trim() || !dbname.trim() || !username.trim() || !password) {
              setFormError("All required fields must be filled before testing.");
              return;
            }
            addMutation.mutate();
          }}
        >
          <div className="qc-field">
            <label className="qc-label" htmlFor="db-name">Display name</label>
            <input
              id="db-name"
              className="qc-input"
              placeholder="e.g. Production Read Replica"
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
            />
          </div>

          <div className="qc-grid-2">
            <div className="qc-field">
              <label className="qc-label" htmlFor="db-host">Host</label>
              <input
                id="db-host"
                className="qc-input mono"
                placeholder="db.internal or demo-target"
                value={host}
                onChange={(e) => setHost(e.target.value)}
                required
              />
            </div>
            <div className="qc-field">
              <label className="qc-label" htmlFor="db-port">Port</label>
              <input
                id="db-port"
                className="qc-input mono"
                type="number"
                min={1}
                max={65535}
                value={port}
                onChange={(e) => setPort(Number(e.target.value))}
                required
              />
            </div>
          </div>

          <div className="qc-grid-2">
            <div className="qc-field">
              <label className="qc-label" htmlFor="db-dbname">Database name</label>
              <input
                id="db-dbname"
                className="qc-input mono"
                placeholder="demo_ecommerce"
                value={dbname}
                onChange={(e) => setDbname(e.target.value)}
                required
              />
            </div>
            <div className="qc-field">
              <label className="qc-label" htmlFor="db-ssl">SSL mode</label>
              <select
                id="db-ssl"
                className="qc-select"
                value={sslmode}
                onChange={(e) => setSslmode(e.target.value)}
              >
                <option value="disable">disable (local Docker)</option>
                <option value="prefer">prefer</option>
                <option value="require">require</option>
                <option value="verify-full">verify-full</option>
              </select>
            </div>
          </div>

          <div className="qc-grid-2">
            <div className="qc-field">
              <label className="qc-label" htmlFor="db-user">Read-only role</label>
              <input
                id="db-user"
                className="qc-input mono"
                placeholder="querycoach"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                required
              />
            </div>
            <div className="qc-field">
              <label className="qc-label" htmlFor="db-pass">Password</label>
              <div className="qc-input-wrap">
                <input
                  id="db-pass"
                  className="qc-input has-right"
                  type={showPassword ? "text" : "password"}
                  placeholder="Write-only, encrypted at rest"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                />
                <button
                  type="button"
                  className="qc-input-right-btn"
                  onClick={() => setShowPassword((p) => !p)}
                  aria-label={showPassword ? "Hide password" : "Show password"}
                >
                  {showPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                </button>
              </div>
              <p className="qc-help">Stored encrypted with Fernet; never logged or returned.</p>
            </div>
          </div>
        </form>
      </Modal>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title="Remove Database Connection"
        description={`Removing "${deleteTarget?.name}" will permanently delete its collected query fingerprints, plans, analyses, and recommendations from QueryCoach. Your target database is never touched.`}
        confirmLabel="Remove Connection"
        busy={deleteMutation.isPending}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => {
          if (deleteTarget) deleteMutation.mutate(deleteTarget.id);
        }}
      />
    </div>
  );
}
