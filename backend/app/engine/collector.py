"""Slow query collector reading pg_stat_statements (FR-03, FR-06, FR-07, docs 5.1)."""

from __future__ import annotations

from typing import Any

from app.engine.fingerprint import fingerprint, is_system_or_utility_query
from app.engine.models import QueryStat


def _detect_time_columns(conn: Any) -> tuple[str, str, str]:
    """Detect pg_stat_statements timing column names across PG <13 and PG 13+."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name = 'pg_stat_statements'
              AND column_name IN ('total_exec_time', 'total_time')
            """
        )
        cols = {str(r[0]) for r in cur.fetchall()}

    if "total_exec_time" in cols:
        return ("total_exec_time", "mean_exec_time", "max_exec_time")
    return ("total_time", "mean_time", "max_time")


def collect(
    conn: Any,
    *,
    limit: int = 100,
    exclude_roles: tuple[str, ...] = (),
) -> list[QueryStat]:
    """Read, filter, fingerprint, and rank top queries from pg_stat_statements."""
    total_col, mean_col, max_col = _detect_time_columns(conn)

    # Read current role so QueryCoach excludes its own diagnostic queries automatically.
    with conn.cursor() as cur:
        cur.execute("SELECT current_user, current_database()")
        role_row = cur.fetchone()
        current_role = str(role_row[0]) if role_row else ""
        current_db = str(role_row[1]) if role_row else ""

        excluded = {r for r in exclude_roles if r}
        if current_role:
            excluded.add(current_role)

        sql = f"""
            SELECT
                s.queryid,
                s.query,
                s.calls,
                s.{total_col} AS total_ms,
                s.{mean_col} AS mean_ms,
                s.{max_col} AS max_ms,
                s.rows,
                s.shared_blks_hit,
                s.shared_blks_read,
                r.rolname
            FROM pg_stat_statements s
            JOIN pg_roles r ON r.oid = s.userid
            JOIN pg_database d ON d.oid = s.dbid
            WHERE d.datname = %s
              AND s.calls > 0
            ORDER BY s.{total_col} DESC
            LIMIT %s
        """
        cur.execute(sql, (current_db, max(limit * 3, 200)))
        rows = cur.fetchall()

    # Aggregate by normalized fingerprint in case multiple queryids normalize identically.
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        queryid, query_text, calls, total_ms, mean_ms, max_ms, q_rows, hit, read, rolname = row
        if rolname in excluded:
            continue
        if not query_text or is_system_or_utility_query(str(query_text)):
            continue

        fp = fingerprint(str(query_text))
        calls_i = int(calls)
        total_f = float(total_ms)
        mean_f = float(mean_ms)
        max_f = float(max_ms)
        rows_i = int(q_rows)
        hit_i = int(hit)
        read_i = int(read)

        if fp.hash not in grouped:
            grouped[fp.hash] = {
                "queryid": int(queryid) if queryid is not None else None,
                "normalized_sql": fp.normalized_sql,
                "calls": calls_i,
                "total_ms": total_f,
                "mean_ms": mean_f,
                "max_ms": max_f,
                "rows": rows_i,
                "shared_blks_hit": hit_i,
                "shared_blks_read": read_i,
            }
        else:
            agg = grouped[fp.hash]
            agg["calls"] += calls_i
            agg["total_ms"] += total_f
            agg["mean_ms"] = agg["total_ms"] / agg["calls"] if agg["calls"] else 0.0
            agg["max_ms"] = max(agg["max_ms"], max_f)
            agg["rows"] += rows_i
            agg["shared_blks_hit"] += hit_i
            agg["shared_blks_read"] += read_i

    grand_total = sum(item["total_ms"] for item in grouped.values())
    results = [
        QueryStat(
            fingerprint=fp_hash,
            normalized_sql=item["normalized_sql"],
            calls=item["calls"],
            total_ms=round(item["total_ms"], 4),
            mean_ms=round(item["mean_ms"], 4),
            max_ms=round(item["max_ms"], 4),
            rows=item["rows"],
            shared_blks_hit=item["shared_blks_hit"],
            shared_blks_read=item["shared_blks_read"],
            impact_pct=round((item["total_ms"] / grand_total) * 100.0, 2)
            if grand_total > 0
            else 0.0,
            source="pg_stat_statements",
            queryid=item["queryid"],
        )
        for fp_hash, item in grouped.items()
    ]
    results.sort(key=lambda s: s.impact_pct, reverse=True)
    return results[:limit]
