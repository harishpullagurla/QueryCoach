import type {
  AnalysisJob,
  CandidateDetail,
  ConnectionRecord,
  PlanSnapshot,
  QueryFingerprint,
  RecommendationOut,
} from "./types";

const BASE = "/api/v1";

function headers(extra?: Record<string, string>): Record<string, string> {
  const apiKey = window.localStorage.getItem("qc_api_key") || "";
  return {
    "Content-Type": "application/json",
    ...(apiKey ? { "X-API-Key": apiKey } : {}),
    ...extra,
  };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: headers(init?.headers as Record<string, string> | undefined),
  });
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      msg = body?.error?.message || msg;
    } catch {
      // ignore non-JSON error
    }
    throw new Error(msg);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export const api = {
  health: () => request<{ status: string; checks: Record<string, string> }>("/health"),

  listConnections: () => request<ConnectionRecord[]>("/connections"),
  createConnection: (payload: {
    name: string;
    host: string;
    port: number;
    dbname: string;
    username: string;
    password: string;
    sslmode: string;
  }) =>
    request<ConnectionRecord>("/connections", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  rerunPreflight: (id: string) =>
    request<ConnectionRecord>(`/connections/${id}/preflight`, { method: "POST" }),
  deleteConnection: (id: string) =>
    request<void>(`/connections/${id}`, { method: "DELETE" }),
  collectQueries: (id: string) =>
    request<{ collected: number; connection_id: string }>(`/connections/${id}/collect`, {
      method: "POST",
    }),
  listQueries: (
    id: string,
    opts?: { search?: string; sort?: string; order?: string; limit?: number; offset?: number }
  ) => {
    const params = new URLSearchParams();
    if (opts?.search) params.set("search", opts.search);
    if (opts?.sort) params.set("sort", opts.sort);
    if (opts?.order) params.set("order", opts.order);
    params.set("limit", String(opts?.limit ?? 50));
    params.set("offset", String(opts?.offset ?? 0));
    return request<{ items: QueryFingerprint[]; total: number }>(
      `/connections/${id}/queries?${params.toString()}`
    );
  },
  getQueryDetail: (id: string) =>
    request<{ query: QueryFingerprint; latest_plan: PlanSnapshot | null }>(`/queries/${id}`),

  startAnalysis: (payload: {
    connection_id: string;
    fingerprint_id?: string | null;
    sql?: string;
    params?: (string | number | boolean | null)[];
    param_sets?: (string | number | boolean | null)[][];
    options: {
      dataset_mode: "full" | "sampled";
      sample_pct: number;
      runs: number;
      warmup: number;
      shortlist_size: number;
      write_benchmark: boolean;
      write_seconds: number;
      write_clients: number;
      write_reps: number;
      write_ratio?: number;
    };
  }) =>
    request<{ id: string; status: string; stage: string | null; progress_pct: number }>(
      "/analyses",
      { method: "POST", body: JSON.stringify(payload) }
    ),
  listAnalyses: () => request<AnalysisJob[]>("/analyses"),
  getAnalysis: (id: string) => request<AnalysisJob>(`/analyses/${id}`),
  cancelAnalysis: (id: string) =>
    request<{ id: string; status: string }>(`/analyses/${id}/cancel`, { method: "POST" }),
  getPlans: (id: string) => request<PlanSnapshot[]>(`/analyses/${id}/plans`),
  getCandidates: (id: string) => request<CandidateDetail[]>(`/analyses/${id}/candidates`),
  getRecommendations: (id: string) =>
    request<RecommendationOut[]>(`/analyses/${id}/recommendations`),

  async downloadReport(id: string): Promise<void> {
    const res = await fetch(`${BASE}/analyses/${id}/report?format=md`, {
      headers: headers(),
    });
    if (!res.ok) throw new Error(`Report download failed (${res.status})`);
    const text = await res.text();
    const blob = new Blob([text], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `querycoach-${id.slice(0, 8)}.md`;
    a.click();
    URL.revokeObjectURL(url);
  },

  eventsUrl: (id: string) => `${BASE}/analyses/${id}/events`,
};

export function fmtBytes(bytes: number | null | undefined): string {
  if (bytes == null) return "—";
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}
