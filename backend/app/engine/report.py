"""Markdown report generator (FR-26, docs section 7.1, 10.1)."""

from __future__ import annotations

from typing import Any


def _fmt_bytes(num: int | None) -> str:
    if num is None:
        return "n/a"
    if num >= 1024 * 1024:
        return f"{num / (1024 * 1024):.2f} MB"
    if num >= 1024:
        return f"{num / 1024:.1f} KB"
    return f"{num} B"


def render_markdown(
    *,
    job_id: str,
    sql_text: str,
    status: str,
    findings: list[dict[str, Any]],
    recommendations: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    environment: dict[str, Any] | None,
) -> str:
    """Render a self-contained shareable Markdown performance report."""
    lines: list[str] = [
        "# QueryCoach Analysis Report",
        "",
        f"- **Job ID:** `{job_id}`",
        f"- **Status:** `{status}`",
        "",
        "## Analysed Query",
        "",
        "```sql",
        sql_text.strip(),
        "```",
        "",
    ]

    if recommendations:
        top = recommendations[0]
        lines.extend(
            [
                "## Top Recommendation",
                "",
                f"- **Verdict:** **{top['verdict'].replace('_', ' ').title()}**",
                f"- **Net score:** `{top['net_score']}`",
                f"- **Read latency gain (measured):** `{top['read']['reduction_pct']}%` "
                f"(`{top['read']['p50_before_ms']} ms` → `{top['read']['p50_after_ms']} ms` p50)",
                f"- **Index size:** `{top['storage']['index_size_mb']} MB` "
                f"(built in `{top['storage']['build_seconds']} s`)",
            ]
        )
        if top.get("write") and top["write"].get("tps_before") is not None:
            w = top["write"]
            oh = w.get("overhead_pct")
            tps_delta = -oh if oh is not None else 0.0
            sign_label = (
                f"`{tps_delta:+.1f}% TPS` (overhead `{oh:.1f}%`)"
                if oh is not None and oh > 1.0
                else f"`{tps_delta:+.1f}% TPS` (no measurable slowdown; likely run variance)"
            )
            lines.append(
                f"- **Write throughput:** {sign_label} "
                f"(`{w['tps_before']}` → `{w['tps_after']}` TPS)"
            )
        lines.extend(
            [
                "",
                f"> {top['explanation']}",
                "",
                "### Apply DDL (production-safe)",
                "",
                "```sql",
                top["ddl"] + ";",
                "```",
                "",
                "### Rollback DDL",
                "",
                "```sql",
                top["rollback_ddl"] + ";",
                "```",
                "",
            ]
        )
    else:
        lines.extend(
            [
                "## Recommendation",
                "",
                "No candidate index passed screening and benchmarking for this query.",
                "",
            ]
        )

    lines.extend(["## Plan Findings", ""])
    if findings:
        for f in findings:
            lines.append(f"- **[{f['severity'].upper()}] {f['type']}** (`{f['node_path']}`): "
                         f"{f['message']}")
    else:
        lines.append("- No major plan bottlenecks detected.")
    lines.append("")

    lines.extend(
        [
            "## All Candidates",
            "",
            (
                "| Index | Status | HypoPG Est. Drop | Measured p50 Gain "
                "| Size | Write Overhead | Reason |"
            ),
            "|---|---|---:|---:|---:|---:|---|",
        ]
    )
    for c in candidates:
        hypo = c.get("hypo") or {}
        bench = c.get("benchmark") or {}
        rec = c.get("recommendation") or {}
        hypo_str = (
            f"{hypo['cost_reduction_pct']:.1f}%"
            if hypo.get("cost_reduction_pct") is not None
            else "—"
        )
        real_str = (
            f"{rec['read_gain_pct']:.1f}%"
            if rec.get("read_gain_pct") is not None
            else "—"
        )
        size_str = _fmt_bytes(bench.get("index_size_bytes") or hypo.get("est_size_bytes"))
        wh_str = (
            f"{bench['write_overhead_pct']:.1f}%"
            if bench.get("write_overhead_pct") is not None
            else "—"
        )
        reason = rec.get("reason") or c.get("status_reason") or "—"
        label = rec.get("verdict") or c.get("status")
        lines.append(
            f"| `{c['table_name']}({', '.join(col['name'] for col in c['columns'])})` "
            f"| `{label}` | {hypo_str} | {real_str} | {size_str} | {wh_str} | {reason} |"
        )
    lines.append("")

    if environment:
        lines.extend(
            [
                "## Environment & Reproducibility",
                "",
                f"- **PostgreSQL version:** `{environment.get('pg_version')}`",
                f"- **Dataset mode:** `{environment.get('dataset_mode')}`"
                + (
                    f" (`{environment.get('sample_pct')}%` sample)"
                    if environment.get("sample_pct")
                    else ""
                ),
                f"- **Container limits:** `{environment.get('container_limits')}`",
                f"- **Random seed:** `{environment.get('random_seed')}`",
                f"- **Tool versions:** `{environment.get('tool_versions')}`",
                "",
            ]
        )

    lines.extend(
        [
            "---",
            "*Illustrative of this workload and sandbox hardware; production results depend "
            "on data distribution, caching, and hardware.*",
            "",
        ]
    )
    return "\n".join(lines)
