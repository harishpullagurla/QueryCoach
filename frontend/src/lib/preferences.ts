export interface AnalysisDefaults {
  dataset_mode: "full" | "sampled";
  sample_pct: number;
  runs: number;
  warmup: number;
  shortlist_size: number;
  write_benchmark: boolean;
  write_seconds: number;
  write_reps: number;
  write_ratio_pct: number;
}

export const DEFAULT_ANALYSIS_PREFS: AnalysisDefaults = {
  dataset_mode: "full",
  sample_pct: 20,
  runs: 20,
  warmup: 3,
  shortlist_size: 3,
  write_benchmark: true,
  write_seconds: 10,
  write_reps: 1,
  write_ratio_pct: 20,
};

const STORAGE_KEY = "qc_analysis_defaults";

export function loadAnalysisDefaults(): AnalysisDefaults {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_ANALYSIS_PREFS;
    const parsed = JSON.parse(raw) as Partial<AnalysisDefaults>;
    return {
      dataset_mode: parsed.dataset_mode === "sampled" ? "sampled" : "full",
      sample_pct: Number.isFinite(parsed.sample_pct)
        ? Math.min(100, Math.max(1, Number(parsed.sample_pct)))
        : DEFAULT_ANALYSIS_PREFS.sample_pct,
      runs: Number.isFinite(parsed.runs)
        ? Math.min(200, Math.max(5, Number(parsed.runs)))
        : DEFAULT_ANALYSIS_PREFS.runs,
      warmup: Number.isFinite(parsed.warmup)
        ? Math.min(50, Math.max(0, Number(parsed.warmup)))
        : DEFAULT_ANALYSIS_PREFS.warmup,
      shortlist_size: Number.isFinite(parsed.shortlist_size)
        ? Math.min(10, Math.max(1, Number(parsed.shortlist_size)))
        : DEFAULT_ANALYSIS_PREFS.shortlist_size,
      write_benchmark:
        typeof parsed.write_benchmark === "boolean"
          ? parsed.write_benchmark
          : DEFAULT_ANALYSIS_PREFS.write_benchmark,
      write_seconds: Number.isFinite(parsed.write_seconds)
        ? Math.min(120, Math.max(5, Number(parsed.write_seconds)))
        : DEFAULT_ANALYSIS_PREFS.write_seconds,
      write_reps: Number.isFinite(parsed.write_reps)
        ? Math.min(5, Math.max(1, Number(parsed.write_reps)))
        : DEFAULT_ANALYSIS_PREFS.write_reps,
      write_ratio_pct: Number.isFinite(parsed.write_ratio_pct)
        ? Math.min(100, Math.max(0, Number(parsed.write_ratio_pct)))
        : DEFAULT_ANALYSIS_PREFS.write_ratio_pct,
    };
  } catch {
    return DEFAULT_ANALYSIS_PREFS;
  }
}

export function saveAnalysisDefaults(prefs: AnalysisDefaults): void {
  window.localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
}
