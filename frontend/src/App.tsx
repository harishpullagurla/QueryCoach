import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { api } from "./api/client";
import { Sidebar, type Screen } from "./components/ui/Sidebar";
import { ComparePage } from "./pages/ComparePage";
import { ConnectionsPage } from "./pages/ConnectionsPage";
import { DocsPage } from "./pages/DocsPage";
import { JobProgressPage } from "./pages/JobProgressPage";
import { NewAnalysisPage } from "./pages/NewAnalysisPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { OverviewPage } from "./pages/OverviewPage";
import { QueryExplorerPage } from "./pages/QueryExplorerPage";
import { RecommendationPage } from "./pages/RecommendationPage";
import { ReportsPage } from "./pages/ReportsPage";
import { SettingsPage } from "./pages/SettingsPage";
import { StyleGuidePage } from "./pages/StyleGuidePage";

function readRoute(pathname: string): { screen: Screen; jobId: string | null } {
  const parts = pathname.split("/").filter(Boolean);
  if (parts.length === 0) return { screen: "overview", jobId: null };
  const jobId = parts.length > 1 && ["jobs", "recommendations"].includes(parts[0])
    ? decodeURIComponent(parts[1])
    : null;
  switch (parts[0]) {
    case "queries": return { screen: "queries", jobId: null };
    case "analyze": return { screen: "new-analysis", jobId: null };
    case "connections": return { screen: "connections", jobId: null };
    case "jobs": return { screen: "progress", jobId };
    case "recommendations": return { screen: "recommendations", jobId };
    case "reports": return { screen: "reports", jobId: null };
    case "compare": return { screen: "compare", jobId: null };
    case "docs": return { screen: "docs", jobId: null };
    case "settings": return { screen: "settings", jobId: null };
    default: return { screen: "not-found", jobId: null };
  }
}

function routeForScreen(screen: Screen, jobId: string | null): string {
  switch (screen) {
    case "queries": return "/queries";
    case "new-analysis": return "/analyze";
    case "connections": return "/connections";
    case "progress": return jobId ? `/jobs/${encodeURIComponent(jobId)}` : "/jobs";
    case "recommendations": return jobId ? `/recommendations/${encodeURIComponent(jobId)}` : "/recommendations";
    case "reports": return "/reports";
    case "compare": return "/compare";
    case "docs": return "/docs";
    case "settings": return "/settings";
    default: return "/";
  }
}

export function App() {
  const initialRoute = readRoute(window.location.pathname);
  const [screen, setScreen] = useState<Screen>(initialRoute.screen);
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [activeConnectionId, setActiveConnectionId] = useState<string | null>(null);
  const [activeJobId, setActiveJobId] = useState<string | null>(initialRoute.jobId);
  const [draftSql, setDraftSql] = useState<string | undefined>(undefined);
  const [draftFpId, setDraftFpId] = useState<string | null>(null);

  const healthQuery = useQuery({
    queryKey: ["health"],
    queryFn: api.health,
    refetchInterval: 15000,
  });

  const connsQuery = useQuery({
    queryKey: ["connections"],
    queryFn: api.listConnections,
  });

  const analysesQuery = useQuery({
    queryKey: ["analyses"],
    queryFn: api.listAnalyses,
    refetchInterval: 5000,
  });

  useEffect(() => {
    if (!activeConnectionId && connsQuery.data?.length) {
      setActiveConnectionId(connsQuery.data[0].id);
    }
  }, [activeConnectionId, connsQuery.data]);

  const activeJobsCount = (analysesQuery.data ?? []).filter(
    (j) => j.status === "queued" || j.status === "running"
  ).length;

  useEffect(() => {
    const restoreRoute = () => {
      const route = readRoute(window.location.pathname);
      setScreen(route.screen);
      setActiveJobId(route.jobId);
    };
    window.addEventListener("popstate", restoreRoute);
    return () => window.removeEventListener("popstate", restoreRoute);
  }, []);

  const navigateScreen = (target: Screen, jobId = activeJobId) => {
    setScreen(target);
    const route = routeForScreen(target, jobId);
    if (window.location.pathname !== route) window.history.pushState({}, "", route);
  };

  if (import.meta.env.DEV && window.location.pathname === "/style") {
    return <StyleGuidePage />;
  }

  const openJob = (id: string, status: string) => {
    setActiveJobId(id);
    navigateScreen(status === "succeeded" ? "recommendations" : "progress", id);
  };

  return (
    <div className="qc-shell">
      <a href="#main-content" className="qc-skip-link">
        Skip to content
      </a>
      <Sidebar
        screen={screen}
        onNavigate={navigateScreen}
        collapsed={collapsed}
        onToggleCollapse={() => setCollapsed((c) => !c)}
        mobileOpen={mobileOpen}
        onToggleMobile={() => setMobileOpen((m) => !m)}
        connections={connsQuery.data ?? []}
        activeConnectionId={activeConnectionId}
        onSelectConnection={setActiveConnectionId}
        apiStatus={healthQuery.data?.status ?? "checking"}
        activeJobsCount={activeJobsCount}
      />

      <div className="qc-main-wrap">
        <main id="main-content" className="qc-main" key={screen} data-screen={screen}>
          {screen === "overview" && (
            <OverviewPage
              activeConnectionId={activeConnectionId}
              onNavigate={navigateScreen}
              onOpenJob={openJob}
            />
          )}
          {screen === "connections" && (
            <ConnectionsPage
              activeConnectionId={activeConnectionId}
              onSelectConnection={setActiveConnectionId}
              onGoQueries={() => navigateScreen("queries")}
            />
          )}
          {screen === "queries" && (
            <QueryExplorerPage
              connectionId={activeConnectionId}
              onGoConnections={() => navigateScreen("connections")}
              onAnalyzeFingerprint={(fp) => {
                setDraftSql(fp.normalized_sql);
                setDraftFpId(fp.id);
                navigateScreen("new-analysis");
              }}
            />
          )}
          {screen === "new-analysis" && (
            <NewAnalysisPage
              connectionId={activeConnectionId}
              initialSql={draftSql}
              initialFingerprintId={draftFpId}
              onGoConnections={() => navigateScreen("connections")}
              onStarted={(jobId) => {
                setActiveJobId(jobId);
                navigateScreen("progress", jobId);
              }}
            />
          )}
          {screen === "progress" && (
            <JobProgressPage
              jobId={activeJobId}
              onSelectJob={(id) => {
                setActiveJobId(id);
                navigateScreen("progress", id);
              }}
              onOpenRecommendation={(id) => {
                setActiveJobId(id);
                navigateScreen("recommendations", id);
              }}
              onRetry={(sql) => {
                setDraftSql(sql);
                setDraftFpId(null);
                navigateScreen("new-analysis");
              }}
            />
          )}
          {screen === "recommendations" && (
            <RecommendationPage
              jobId={activeJobId}
              onSelectJob={(id) => {
                setActiveJobId(id);
                navigateScreen("recommendations", id);
              }}
              onNewAnalysis={() => navigateScreen("new-analysis")}
            />
          )}
          {screen === "reports" && (
            <ReportsPage
              onOpenJob={openJob}
              onNewAnalysis={() => navigateScreen("new-analysis")}
              onCompare={() => navigateScreen("compare")}
            />
          )}
          {screen === "compare" && (
            <ComparePage onNewAnalysis={() => navigateScreen("new-analysis")} />
          )}
          {screen === "docs" && <DocsPage />}
          {screen === "settings" && <SettingsPage />}
          {screen === "not-found" && (
            <NotFoundPage onGoHome={() => navigateScreen("overview", null)} />
          )}
        </main>
        <footer className="qc-app-footer">
          <div className="qc-app-footer-inner">
            <div className="qc-footer-meta">
              <span className="qc-footer-brand">QueryCoach</span>
              <span className="mono">v0.1.0</span>
              <span className="qc-footer-sep">·</span>
              <span>Read-only target · Sandbox proven</span>
            </div>
            <div className="qc-footer-links">
              <button
                type="button"
                className="qc-footer-link"
                onClick={() => navigateScreen("docs")}
              >
                Setup & Safety Guide
              </button>
              <button
                type="button"
                className="qc-footer-link"
                onClick={() => navigateScreen("compare")}
              >
                Compare Runs
              </button>
              <button
                type="button"
                className="qc-footer-link"
                onClick={() => navigateScreen("settings")}
              >
                Settings
              </button>
              <span className="qc-footer-status">
                <span className={`qc-dot ${healthQuery.data?.status === "ok" ? "ok" : "error"}`} />
                {healthQuery.data?.status === "ok" ? "API online" : "API checking"}
              </span>
            </div>
          </div>
        </footer>
      </div>
    </div>
  );
}
