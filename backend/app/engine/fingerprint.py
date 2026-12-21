"""Query fingerprinting and system/utility statement filtering (FR-06, docs section 5.1)."""

from __future__ import annotations

import hashlib
import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from app.engine.models import Fingerprint

_SYSTEM_SCHEMAS = ("pg_catalog", "information_schema")
_INTERNAL_RELATIONS = (
    "pg_stat_statements",
    "pg_stat_user_indexes",
    "pg_stat_activity",
    "pg_stats",
    "pg_indexes",
    "pg_extension",
    "pg_roles",
    "hypopg",
)
_UTILITY_PREFIXES = (
    "BEGIN",
    "COMMIT",
    "ROLLBACK",
    "SAVEPOINT",
    "RELEASE",
    "SET",
    "RESET",
    "SHOW",
    "DEALLOCATE",
    "DISCARD",
    "LISTEN",
    "UNLISTEN",
    "NOTIFY",
    "VACUUM",
    "ANALYZE",
    "EXPLAIN",
    "PREPARE",
    "CHECKPOINT",
    "CREATE EXTENSION",
    "SELECT PG_STAT_STATEMENTS_RESET",
    "SELECT HYPOPG_",
)
_WHITESPACE_RE = re.compile(r"\s+")
_EXISTING_PARAM_RE = re.compile(r"^\$\d+$")


def _normalize_whitespace(sql: str) -> str:
    return _WHITESPACE_RE.sub(" ", sql).strip().rstrip(";").strip()


def fingerprint(sql: str) -> Fingerprint:
    """Replace literal values with $1, $2 placeholders and compute a SHA-256 hash.

    Already-normalized queries from pg_stat_statements (containing $1, $2) are
    preserved cleanly and hashed deterministically.
    """
    raw = _normalize_whitespace(sql)
    if not raw:
        digest = hashlib.sha256(b"").hexdigest()
        return Fingerprint(hash=digest, normalized_sql="")

    try:
        parsed = sqlglot.parse_one(raw, read="postgres")
    except ParseError:
        lowered = raw.lower()
        return Fingerprint(
            hash=hashlib.sha256(lowered.encode("utf-8")).hexdigest(),
            normalized_sql=raw,
        )

    counter = 0

    def _replace_literals(node: exp.Expression) -> exp.Expression:
        nonlocal counter
        if isinstance(node, exp.Literal):
            # Do not rewrite the numeric index inside an existing $1 / $2 Parameter node.
            if isinstance(node.parent, exp.Parameter):
                return node
            counter += 1
            return exp.Parameter(this=exp.Var(this=str(counter)))
        if isinstance(node, exp.Boolean):
            counter += 1
            return exp.Parameter(this=exp.Var(this=str(counter)))
        if isinstance(node, exp.Null):
            # Keep IS NULL / IS NOT NULL semantic meaning intact.
            if isinstance(node.parent, exp.Is):
                return node
            counter += 1
            return exp.Parameter(this=exp.Var(this=str(counter)))
        if isinstance(node, exp.Placeholder) and node.this is not None:
            text = str(node.this)
            if _EXISTING_PARAM_RE.match(f"${text}"):
                return exp.Parameter(this=exp.Var(this=text))
        return node

    def _transform(node: exp.Expression) -> exp.Expression:
        nonlocal counter
        if isinstance(node, exp.Neg) and isinstance(node.this, exp.Literal):
            counter += 1
            return exp.Parameter(this=exp.Var(this=str(counter)))
        return _replace_literals(node)

    # Collapse IN (lit, lit, ...) to IN ($n) so list-length variants share a fingerprint.
    normalized_tree = parsed.transform(_transform)
    for in_expr in normalized_tree.find_all(exp.In):
        if in_expr.expressions and all(
            isinstance(item, exp.Parameter) for item in in_expr.expressions
        ):
            in_expr.set("expressions", [in_expr.expressions[0]])

    # Remove SQL comments so identical queries with different comments match.
    normalized_sql = _normalize_whitespace(normalized_tree.sql(dialect="postgres", comments=False))
    digest = hashlib.sha256(normalized_sql.lower().encode("utf-8")).hexdigest()
    return Fingerprint(hash=digest, normalized_sql=normalized_sql)


def is_system_or_utility_query(sql: str) -> bool:
    """Return True for pg_catalog, information_schema, utility, and QueryCoach queries."""
    cleaned = _normalize_whitespace(sql)
    if not cleaned:
        return True

    upper = cleaned.upper()
    if any(upper == prefix or upper.startswith(f"{prefix} ") for prefix in _UTILITY_PREFIXES):
        return True
    # Also catch SELECT hypopg_reset() / SELECT pg_stat_statements_reset() variants.
    if upper.startswith("SELECT HYPOPG_") or upper.startswith("SELECT PG_STAT_STATEMENTS"):
        return True

    lower = cleaned.lower()
    if any(f"{schema}." in lower for schema in _SYSTEM_SCHEMAS):
        return True
    return any(re.search(rf"\b{rel}\b", lower) is not None for rel in _INTERNAL_RELATIONS)
