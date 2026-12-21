"""Read-only PostgreSQL catalog introspection for pg_stats, columns, and existing indexes."""

from __future__ import annotations

from typing import Any

from app.engine.models import ColumnStat, ExistingIndex


def fetch_table_columns(conn: Any, tables: list[str] | tuple[str, ...]) -> dict[str, set[str]]:
    """Return {table_name: {column_name, ...}} for public/visible tables."""
    clean = [t.lower() for t in tables if t]
    if not clean:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT c.relname, a.attname
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_attribute a ON a.attrelid = c.oid
            WHERE c.relkind IN ('r', 'p', 'v', 'm')
              AND n.nspname = ANY(current_schemas(false))
              AND LOWER(c.relname) = ANY(%s)
              AND a.attnum > 0
              AND NOT a.attisdropped
            """,
            (clean,),
        )
        rows = cur.fetchall()
    result: dict[str, set[str]] = {}
    for relname, attname in rows:
        result.setdefault(str(relname).lower(), set()).add(str(attname).lower())
    return result


def fetch_table_row_estimates(conn: Any, tables: list[str] | tuple[str, ...]) -> dict[str, int]:
    """Return {table_name: estimated_rows} from pg_class.reltuples."""
    clean = [t.lower() for t in tables if t]
    if not clean:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT c.relname, GREATEST(c.reltuples, 0)::bigint
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind IN ('r', 'p', 'm')
              AND n.nspname = ANY(current_schemas(false))
              AND LOWER(c.relname) = ANY(%s)
            """,
            (clean,),
        )
        rows = cur.fetchall()
    return {str(relname).lower(): int(est) for relname, est in rows}


def fetch_column_stats(
    conn: Any,
    tables: list[str] | tuple[str, ...],
) -> dict[tuple[str, str], ColumnStat]:
    """Read pg_stats selectivity metrics (n_distinct, null_frac, correlation)."""
    clean = [t.lower() for t in tables if t]
    if not clean:
        return {}
    row_estimates = fetch_table_row_estimates(conn, clean)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT tablename, attname, n_distinct, null_frac, correlation
            FROM pg_stats
            WHERE schemaname = ANY(current_schemas(false))
              AND LOWER(tablename) = ANY(%s)
            """,
            (clean,),
        )
        rows = cur.fetchall()
    stats: dict[tuple[str, str], ColumnStat] = {}
    for tablename, attname, n_distinct, null_frac, correlation in rows:
        t = str(tablename).lower()
        c = str(attname).lower()
        stats[(t, c)] = ColumnStat(
            table_name=t,
            column_name=c,
            n_distinct=float(n_distinct) if n_distinct is not None else 0.0,
            null_frac=float(null_frac) if null_frac is not None else 0.0,
            correlation=float(correlation) if correlation is not None else 0.0,
            row_estimate=row_estimates.get(t, 0),
        )
    return stats


def fetch_existing_indexes(
    conn: Any,
    tables: list[str] | tuple[str, ...],
) -> list[ExistingIndex]:
    """Read existing indexes and exact key column names + ASC/DESC directions from pg_index."""
    clean = [t.lower() for t in tables if t]
    if not clean:
        return []
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                ic.relname AS index_name,
                tc.relname AS table_name,
                am.amname AS access_method,
                ix.indisunique,
                ix.indisprimary,
                ix.indnkeyatts,
                ix.indkey::int2[] AS indkey,
                ix.indoption::int2[] AS indoption,
                pg_get_indexdef(ix.indexrelid) AS definition,
                ARRAY(
                    SELECT a.attname
                    FROM unnest(ix.indkey::int2[]) WITH ORDINALITY AS k(attnum, ord)
                    LEFT JOIN pg_attribute a
                      ON a.attrelid = tc.oid AND a.attnum = k.attnum
                    WHERE k.ord <= ix.indnkeyatts
                    ORDER BY k.ord
                ) AS col_names
            FROM pg_index ix
            JOIN pg_class tc ON tc.oid = ix.indrelid
            JOIN pg_namespace n ON n.oid = tc.relnamespace
            JOIN pg_class ic ON ic.oid = ix.indexrelid
            JOIN pg_am am ON am.oid = ic.relam
            WHERE n.nspname = ANY(current_schemas(false))
              AND LOWER(tc.relname) = ANY(%s)
              AND ix.indisvalid
            ORDER BY tc.relname, ic.relname
            """,
            (clean,),
        )
        rows = cur.fetchall()

    indexes: list[ExistingIndex] = []
    for row in rows:
        (
            index_name,
            table_name,
            access_method,
            is_unique,
            is_primary,
            indnkeyatts,
            _indkey,
            indoption,
            definition,
            col_names,
        ) = row
        # Skip expression-only columns (attname is None).
        n_keys = int(indnkeyatts or 0)
        opts = list(indoption or [])[:n_keys]
        cols: list[str] = []
        dirs: list[str] = []
        for idx, col in enumerate(col_names or []):
            if col is None:
                continue
            cols.append(str(col).lower())
            # Bit 0 (0x01) of indoption indicates DESC order for B-tree indexes.
            opt_val = int(opts[idx]) if idx < len(opts) else 0
            dirs.append("DESC" if (opt_val & 1) else "ASC")
        indexes.append(
            ExistingIndex(
                index_name=str(index_name),
                table_name=str(table_name).lower(),
                columns=tuple(cols),
                directions=tuple(dirs),
                is_unique=bool(is_unique),
                is_primary=bool(is_primary),
                definition=str(definition),
                access_method=str(access_method).lower(),
            )
        )
    return indexes
