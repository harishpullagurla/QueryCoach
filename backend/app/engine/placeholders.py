"""PostgreSQL-aware positional placeholder scanner and binder ($1, $2, ...).

Skips single-quoted strings, E'...' escaped strings, double-quoted identifiers,
-- line comments, nested /* ... */ block comments, and $tag$...$tag$ dollar quotes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_DOLLAR_QUOTE_RE = re.compile(r"\$(?:[a-zA-Z_][a-zA-Z0-9_]*)?\$")
_PARAM_RE = re.compile(r"\$(\d+)\b")


@dataclass(frozen=True)
class PlaceholderOccurrence:
    index: int
    start: int
    end: int


def _skip_quoted(sql: str, start: int, quote: str, escape_backslash: bool = False) -> int:
    i = start + 1
    n = len(sql)
    while i < n:
        ch = sql[i]
        if escape_backslash and ch == "\\":
            i += 2
            continue
        if ch == quote:
            if i + 1 < n and sql[i + 1] == quote:
                i += 2
                continue
            return i + 1
        i += 1
    return n


def scan_placeholders(sql: str) -> list[PlaceholderOccurrence]:
    """Return all genuine PostgreSQL positional parameters ($1, $2, ...) in textual order."""
    out: list[PlaceholderOccurrence] = []
    i = 0
    n = len(sql)

    while i < n:
        ch = sql[i]
        if ch in ("'", '"'):
            prev = sql[i - 1] if i > 0 else ""
            prev2 = sql[i - 2] if i > 1 else ""
            is_escape = (
                ch == "'"
                and prev in ("e", "E")
                and not (prev2.isalnum() or prev2 in ("_", "$"))
            )
            i = _skip_quoted(sql, i, ch, escape_backslash=is_escape)
            continue
        if sql.startswith("--", i):
            nl = sql.find("\n", i + 2)
            i = n if nl < 0 else nl + 1
            continue
        if sql.startswith("/*", i):
            depth = 1
            i += 2
            while i < n and depth > 0:
                if sql.startswith("/*", i):
                    depth += 1
                    i += 2
                elif sql.startswith("*/", i):
                    depth -= 1
                    i += 2
                else:
                    i += 1
            continue
        if ch == "$":
            dq = _DOLLAR_QUOTE_RE.match(sql, i)
            if dq:
                tag = dq.group(0)
                close = sql.find(tag, i + len(tag))
                i = n if close < 0 else close + len(tag)
                continue
            pm = _PARAM_RE.match(sql, i)
            if pm:
                idx = int(pm.group(1))
                if idx >= 1:
                    out.append(PlaceholderOccurrence(index=idx, start=i, end=pm.end()))
                i = pm.end()
                continue
        i += 1
    return out


def has_placeholders(sql: str) -> bool:
    return bool(scan_placeholders(sql))


def max_placeholder_index(sql: str) -> int:
    occurrences = scan_placeholders(sql)
    return max((o.index for o in occurrences), default=0)


def bind_positional_params(
    sql: str,
    params: tuple[Any, ...] | list[Any],
) -> tuple[str, tuple[Any, ...]]:
    """Convert $1, $2 placeholders to psycopg %s placeholders respecting order & reuse.

    Handles repeated placeholders (e.g. a = $1 OR b = $1) and reordered placeholders
    (e.g. a = $2 AND b = $1) cleanly without touching literals or comments.
    """
    occurrences = scan_placeholders(sql)
    if not occurrences:
        return sql, ()

    parts: list[str] = []
    bound: list[Any] = []
    cursor = 0
    for occ in occurrences:
        if occ.index > len(params):
            raise ValueError(
                f"Query references ${occ.index} but only {len(params)} parameter value(s) supplied."
            )
        parts.append(sql[cursor : occ.start])
        parts.append("%s")
        bound.append(params[occ.index - 1])
        cursor = occ.end
    parts.append(sql[cursor:])
    return "".join(parts), tuple(bound)
