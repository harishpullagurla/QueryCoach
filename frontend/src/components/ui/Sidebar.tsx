import {
  Activity,
  ArrowRightLeft,
  BookOpen,
  ChevronDown,
  Code2,
  Database,
  FileText,
  LayoutDashboard,
  Menu,
  Moon,
  ScanSearch,
  Settings2,
  Sparkles,
  Sun,
  X,
} from "lucide-react";

import type { ConnectionRecord } from "../../api/types";
import { useTheme } from "../../lib/theme";
import { BrandMark } from "./BrandMark";

export type Screen =
  | "overview"
  | "queries"
  | "new-analysis"
  | "connections"
  | "progress"
  | "recommendations"
  | "reports"
  | "compare"
  | "docs"
  | "settings"
  | "not-found";

export function Sidebar({
  screen,
  onNavigate,
  mobileOpen,
  onToggleMobile,
  connections,
  activeConnectionId,
  onSelectConnection,
  apiStatus,
  activeJobsCount,
}: {
  screen: Screen;
  onNavigate: (s: Screen) => void;
  collapsed: boolean;
  onToggleCollapse: () => void;
  mobileOpen: boolean;
  onToggleMobile: () => void;
  connections: ConnectionRecord[];
  activeConnectionId: string | null;
  onSelectConnection: (id: string) => void;
  apiStatus: string;
  activeJobsCount: number;
}) {
  const { theme, toggleTheme } = useTheme();
  const items = [
    { id: "overview" as const, label: "Overview", icon: LayoutDashboard },
    { id: "queries" as const, label: "Query Explorer", icon: Code2 },
    { id: "progress" as const, label: "Job Progress", icon: Activity, badge: activeJobsCount },
    { id: "recommendations" as const, label: "Recommendations", icon: Sparkles },
    { id: "reports" as const, label: "Reports & History", icon: FileText },
  ];
  const navigate = (target: Screen) => {
    onNavigate(target);
    if (mobileOpen) onToggleMobile();
  };
  const activeConnection = connections.find((connection) => connection.id === activeConnectionId);
  const activeDbLabel = activeConnection
    ? `${activeConnection.name} (${activeConnection.dbname})`
    : "No database connected";

  return (
    <>
      <header className={`qc-topbar ${mobileOpen ? "menu-open" : ""}`}>
        <button className="qc-topbar-brand" type="button" onClick={() => navigate("overview")}>
          <BrandMark size={36} />
          <span className="qc-brand-text">
            <span className="qc-brand-title">QueryCoach</span>
            <span className="qc-brand-sub">PostgreSQL Advisor</span>
          </span>
        </button>
        <nav className="qc-topnav" aria-label="Primary navigation">
          {items.map(({ id, label, icon: Icon, badge }) => (
            <button
              key={id}
              className={`qc-topnav-link ${screen === id ? "active" : ""}`}
              type="button"
              aria-current={screen === id ? "page" : undefined}
              onClick={() => navigate(id)}
            >
              <Icon size={16} strokeWidth={1.9} />
              <span>{label}</span>
              {badge ? <span className="qc-nav-badge">{badge}</span> : null}
            </button>
          ))}
        </nav>
        <button className="qc-new-analysis-link" type="button" onClick={() => navigate("new-analysis")}>
          <ScanSearch size={16} /> <span>New Analysis</span>
        </button>
        <span className="qc-topbar-divider" aria-hidden="true" />
        <div className="qc-topbar-actions">
          <label className="qc-db-pill" title={activeDbLabel}>
            <Database size={15} />
            <span className="qc-db-dot" />
            <span className="qc-db-label">{activeDbLabel}</span>
            <ChevronDown size={13} className="qc-db-chevron" />
            <select
              id="qc-db-select"
              className="qc-db-native-select"
              aria-label="Active database"
              value={activeConnectionId ?? ""}
              onChange={(event) => onSelectConnection(event.target.value)}
            >
              {connections.length === 0 && <option value="">No database connected</option>}
              {connections.map((connection) => (
                <option key={connection.id} value={connection.id}>
                  {connection.name} ({connection.dbname})
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className={`qc-icon-action qc-connections-action ${screen === "connections" ? "active" : ""}`}
            title="Manage connections"
            aria-label="Manage connections"
            aria-current={screen === "connections" ? "page" : undefined}
            onClick={() => navigate("connections")}
          >
            <Database size={16} />
          </button>
          <button
            type="button"
            className="qc-icon-action qc-api-indicator"
            title={`API ${apiStatus === "ok" ? "Connected" : apiStatus}`}
            aria-label={`API ${apiStatus === "ok" ? "Connected" : apiStatus}`}
            onClick={() => navigate("settings")}
          >
            <span className={`qc-dot ${apiStatus === "ok" ? "ok" : "error"}`} />
            <span className="qc-api-label">{apiStatus === "ok" ? "Connected" : "API status"}</span>
          </button>
          <button
            type="button"
            className="qc-icon-action"
            title={theme === "light" ? "Switch to dark mode" : "Switch to light mode"}
            aria-label="Toggle color theme"
            onClick={toggleTheme}
          >
            {theme === "light" ? <Moon size={16} /> : <Sun size={16} />}
          </button>
          <button
            type="button"
            className={`qc-icon-action ${screen === "settings" ? "active" : ""}`}
            title="Settings"
            aria-label="Settings"
            aria-current={screen === "settings" ? "page" : undefined}
            onClick={() => navigate("settings")}
          >
            <Settings2 size={16} />
          </button>
          <button
            type="button"
            className="qc-mobile-menu-button"
            onClick={onToggleMobile}
            aria-label={mobileOpen ? "Close navigation" : "Open navigation"}
            aria-expanded={mobileOpen}
          >
            {mobileOpen ? <X size={20} /> : <Menu size={20} />}
          </button>
        </div>
      </header>
      {mobileOpen && <button className="qc-mobile-scrim" aria-label="Close menu" onClick={onToggleMobile} />}
      <div className={`qc-mobile-sheet ${mobileOpen ? "open" : ""}`}>
        <div className="qc-mobile-sheet-nav">
          {items.map(({ id, label, icon: Icon, badge }) => (
            <button
              key={id}
              className={`qc-topnav-link ${screen === id ? "active" : ""}`}
              type="button"
              aria-current={screen === id ? "page" : undefined}
              onClick={() => navigate(id)}
            >
              <Icon size={18} /> <span>{label}</span>
              {badge ? <span className="qc-nav-badge">{badge}</span> : null}
            </button>
          ))}
          <button
            className={`qc-topnav-link ${screen === "connections" ? "active" : ""}`}
            type="button"
            aria-current={screen === "connections" ? "page" : undefined}
            onClick={() => navigate("connections")}
          >
            <Database size={18} /><span>Manage connections</span>
          </button>
          <button
            className={`qc-topnav-link ${screen === "compare" ? "active" : ""}`}
            type="button"
            aria-current={screen === "compare" ? "page" : undefined}
            onClick={() => navigate("compare")}
          >
            <ArrowRightLeft size={18} /><span>Compare Runs</span>
          </button>
          <button
            className={`qc-topnav-link ${screen === "docs" ? "active" : ""}`}
            type="button"
            aria-current={screen === "docs" ? "page" : undefined}
            onClick={() => navigate("docs")}
          >
            <BookOpen size={18} /><span>Setup & Safety Guide</span>
          </button>
          <button
            className={`qc-topnav-link ${screen === "settings" ? "active" : ""}`}
            type="button"
            aria-current={screen === "settings" ? "page" : undefined}
            onClick={() => navigate("settings")}
          >
            <Settings2 size={18} /><span>Settings</span>
          </button>
          {screen !== "new-analysis" && (
            <button className="qc-mobile-new-analysis" type="button" onClick={() => navigate("new-analysis")}>
              <ScanSearch size={18} /> New Analysis
            </button>
          )}
        </div>
        <div className="qc-mobile-db-switch">
          <span className="qc-mobile-db-label">Active database</span>
          <label className="qc-db-pill qc-db-pill-mobile" title={activeDbLabel}>
            <Database size={15} />
            <span className="qc-db-dot" />
            <span className="qc-db-label">{activeDbLabel}</span>
            <ChevronDown size={13} className="qc-db-chevron" />
            <select
              aria-label="Active database (mobile)"
              className="qc-db-native-select"
              value={activeConnectionId ?? ""}
              onChange={(event) => onSelectConnection(event.target.value)}
            >
              {connections.length === 0 && <option value="">No database connected</option>}
              {connections.map((connection) => (
                <option key={connection.id} value={connection.id}>
                  {connection.name} ({connection.dbname})
                </option>
              ))}
            </select>
          </label>
        </div>
        {activeConnection && <p className="qc-mobile-db-note">Connected to {activeConnection.name}</p>}
      </div>
    </>
  );
}
