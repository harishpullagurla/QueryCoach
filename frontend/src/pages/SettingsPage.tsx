import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, KeyRound, Moon, RefreshCw, ShieldCheck, Sliders, Sun } from "lucide-react";

import { api } from "../api/client";
import {
  DEFAULT_ANALYSIS_PREFS,
  loadAnalysisDefaults,
  saveAnalysisDefaults,
  type AnalysisDefaults,
} from "../lib/preferences";
import { useTheme } from "../lib/theme";
import { Badge, Button, Card, CardHeader } from "../components/ui/Primitives";
import { useToast } from "../components/ui/Toast";

export function SettingsPage() {
  const { theme, setTheme } = useTheme();
  const toast = useToast();

  const [apiKeyDraft, setApiKeyDraft] = useState(
    () => window.localStorage.getItem("qc_api_key") || ""
  );
  const [prefs, setPrefs] = useState<AnalysisDefaults>(() => loadAnalysisDefaults());

  const healthQuery = useQuery({
    queryKey: ["health"],
    queryFn: api.health,
  });

  const handleSaveKey = () => {
    if (apiKeyDraft.trim()) {
      window.localStorage.setItem("qc_api_key", apiKeyDraft.trim());
    } else {
      window.localStorage.removeItem("qc_api_key");
    }
    toast.push("API key preference saved.", "success");
    void healthQuery.refetch();
  };

  const handleSavePrefs = () => {
    saveAnalysisDefaults(prefs);
    toast.push("Default analysis settings saved.", "success");
  };

  const handleResetPrefs = () => {
    setPrefs(DEFAULT_ANALYSIS_PREFS);
    saveAnalysisDefaults(DEFAULT_ANALYSIS_PREFS);
    toast.push("Restored default analysis settings.", "info");
  };

  const checks = healthQuery.data?.checks ?? {};

  return (
    <div className="qc-stack">
      <div className="qc-page-header">
        <div>
          <h1 className="qc-page-title">Settings</h1>
          <p className="qc-page-desc">
            Configure appearance, optional API authentication, default sandbox parameters, and
            inspect live service health.
          </p>
        </div>
      </div>

      <div className="qc-grid-2">
        <Card>
          <CardHeader
            title={
              <>
                <Sun size={15} color="var(--accent)" /> Appearance
              </>
            }
            subtitle="Choose how QueryCoach renders on this browser"
          />
          <div style={{ display: "flex", gap: 10 }}>
            <Button
              variant={theme === "dark" ? "primary" : "secondary"}
              onClick={() => setTheme("dark")}
              style={{ flex: 1 }}
            >
              <Moon size={15} /> Dark Theme
            </Button>
            <Button
              variant={theme === "light" ? "primary" : "secondary"}
              onClick={() => setTheme("light")}
              style={{ flex: 1 }}
            >
              <Sun size={15} /> Light Theme
            </Button>
          </div>
          <p className="qc-help" style={{ marginTop: 12 }}>
            Saved automatically to browser local storage with zero flash on reload.
          </p>
        </Card>

        <Card>
          <CardHeader
            title={
              <>
                <ShieldCheck size={15} color="var(--success)" /> System Health
              </>
            }
            subtitle="Live checks from /api/v1/health"
            action={
              <Button
                variant="ghost"
                size="sm"
                onClick={() => void healthQuery.refetch()}
                disabled={healthQuery.isFetching}
              >
                <RefreshCw size={13} /> Refresh
              </Button>
            }
          />
          <div className="qc-stack" style={{ gap: 10 }}>
            <div className="qc-kv-row">
              <span>Overall status</span>
              <Badge tone={healthQuery.data?.status === "ok" ? "success" : "danger"}>
                {healthQuery.data?.status ?? "checking"}
              </Badge>
            </div>
            <div className="qc-kv-row">
              <span>App Database (PostgreSQL)</span>
              <Badge tone={checks.app_db === "ok" ? "success" : "danger"}>
                {checks.app_db ?? "—"}
              </Badge>
            </div>
            <div className="qc-kv-row">
              <span>Job Queue (Redis / RQ)</span>
              <Badge tone={checks.redis === "ok" ? "success" : "danger"}>
                {checks.redis ?? "—"}
              </Badge>
            </div>
            <div className="qc-kv-row">
              <span>API Auth Mode</span>
              <Badge tone={checks.auth_mode === "api_key" ? "indigo" : "neutral"}>
                {checks.auth_mode === "api_key" ? "API key enforced" : "Local single-user"}
              </Badge>
            </div>
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader
          title={
            <>
              <KeyRound size={15} color="var(--accent)" /> Security & API Access
            </>
          }
          subtitle="Optional X-API-Key header sent with requests when API_KEY is configured on the server"
        />
        <div className="qc-grid-2" style={{ alignItems: "end" }}>
          <div className="qc-field" style={{ marginBottom: 0 }}>
            <label className="qc-label" htmlFor="settings-api-key">
              API Key Header Value
            </label>
            <input
              id="settings-api-key"
              className="qc-input mono"
              type="password"
              placeholder="Leave empty for local localhost-only mode"
              value={apiKeyDraft}
              onChange={(e) => setApiKeyDraft(e.target.value)}
            />
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            <Button variant="primary" onClick={handleSaveKey}>
              <CheckCircle2 size={14} /> Save Key
            </Button>
            <Button
              variant="secondary"
              onClick={() => {
                setApiKeyDraft("");
                window.localStorage.removeItem("qc_api_key");
                toast.push("Cleared stored API key.", "info");
              }}
            >
              Clear
            </Button>
          </div>
        </div>
        <p className="qc-help" style={{ marginTop: 10 }}>
          Stored only in this browser. Never expose QueryCoach beyond <span className="mono">127.0.0.1</span>{" "}
          without setting <span className="mono">API_KEY</span> and terminating TLS in front of it.
        </p>
      </Card>

      <Card>
        <CardHeader
          title={
            <>
              <Sliders size={15} color="var(--cyan)" /> Default Analysis Configuration
            </>
          }
          subtitle="Pre-filled automatically whenever you open New Analysis"
        />
        <div className="qc-grid-3">
          <div className="qc-field">
            <label className="qc-label" htmlFor="def-mode">Dataset Mode</label>
            <select
              id="def-mode"
              className="qc-select"
              value={prefs.dataset_mode}
              onChange={(e) =>
                setPrefs((p) => ({
                  ...p,
                  dataset_mode: e.target.value === "sampled" ? "sampled" : "full",
                }))
              }
            >
              <option value="full">Full copy</option>
              <option value="sampled">Sampled copy</option>
            </select>
          </div>
          <div className="qc-field">
            <label className="qc-label" htmlFor="def-runs">Measured Read Runs</label>
            <input
              id="def-runs"
              className="qc-input mono"
              type="number"
              min={5}
              max={200}
              value={prefs.runs}
              onChange={(e) => setPrefs((p) => ({ ...p, runs: Number(e.target.value) }))}
            />
          </div>
          <div className="qc-field">
            <label className="qc-label" htmlFor="def-warmup">Warm-up Runs</label>
            <input
              id="def-warmup"
              className="qc-input mono"
              type="number"
              min={0}
              max={50}
              value={prefs.warmup}
              onChange={(e) => setPrefs((p) => ({ ...p, warmup: Number(e.target.value) }))}
            />
          </div>
          <div className="qc-field">
            <label className="qc-label" htmlFor="def-shortlist">Shortlist Size</label>
            <input
              id="def-shortlist"
              className="qc-input mono"
              type="number"
              min={1}
              max={10}
              value={prefs.shortlist_size}
              onChange={(e) => setPrefs((p) => ({ ...p, shortlist_size: Number(e.target.value) }))}
            />
          </div>
          <div className="qc-field">
            <label className="qc-label" htmlFor="def-write-sec">Write Benchmark (s)</label>
            <input
              id="def-write-sec"
              className="qc-input mono"
              type="number"
              min={5}
              max={120}
              value={prefs.write_seconds}
              onChange={(e) => setPrefs((p) => ({ ...p, write_seconds: Number(e.target.value) }))}
            />
          </div>
          <div className="qc-field">
            <label className="qc-label" htmlFor="def-write-reps">Write Repetitions</label>
            <input
              id="def-write-reps"
              className="qc-input mono"
              type="number"
              min={1}
              max={5}
              value={prefs.write_reps}
              onChange={(e) => setPrefs((p) => ({ ...p, write_reps: Number(e.target.value) }))}
            />
          </div>
          <div className="qc-field">
            <label className="qc-label" htmlFor="def-write-ratio">Workload Write Share (%)</label>
            <input
              id="def-write-ratio"
              className="qc-input mono"
              type="number"
              min={0}
              max={100}
              value={prefs.write_ratio_pct}
              onChange={(e) => setPrefs((p) => ({ ...p, write_ratio_pct: Number(e.target.value) }))}
            />
          </div>
          <div className="qc-field">
            <label className="qc-label" htmlFor="def-sample-pct">Sample Size (%)</label>
            <input
              id="def-sample-pct"
              className="qc-input mono"
              type="number"
              min={1}
              max={100}
              value={prefs.sample_pct}
              onChange={(e) => setPrefs((p) => ({ ...p, sample_pct: Number(e.target.value) }))}
            />
          </div>
        </div>
        <label
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: 8,
            marginBottom: 16,
            cursor: "pointer",
            fontSize: 13,
          }}
        >
          <input
            type="checkbox"
            checked={prefs.write_benchmark}
            onChange={(e) => setPrefs((p) => ({ ...p, write_benchmark: e.target.checked }))}
          />
          Enable <span className="mono">pgbench</span> write benchmark by default
        </label>
        <div style={{ display: "flex", gap: 8 }}>
          <Button variant="primary" onClick={handleSavePrefs}>
            Save Defaults
          </Button>
          <Button variant="secondary" onClick={handleResetPrefs}>
            Reset
          </Button>
        </div>
      </Card>
    </div>
  );
}
