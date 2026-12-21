"""SQL safety validation ensuring only single read-only SELECT statements hit target DBs."""

from __future__ import annotations

from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError


class UnsafeSQLError(ValueError):
    """Raised when SQL is empty, multi-statement, unparseable, or potentially mutating."""


# AST node types allowed as top-level statements on a target database.
_ALLOWED_ROOT_TYPES = (
    exp.Select,
    exp.Union,
    exp.Intersect,
    exp.Except,
    exp.Subquery,
)

# Forbidden node types anywhere in the AST (blocks write-CTEs like WITH x AS (DELETE ...)).
_FORBIDDEN_ANYWHERE = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.TruncateTable,
    exp.Command,
    exp.Copy,
    exp.Set,
    exp.Grant,
    exp.Revoke,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Lock,
)


def parse_single_statement(sql: str) -> exp.Expr:
    """Parse SQL using the PostgreSQL dialect and require exactly one statement."""
    cleaned = sql.strip()
    if not cleaned:
        raise UnsafeSQLError("SQL statement is empty.")

    try:
        statements = [s for s in sqlglot.parse(cleaned, read="postgres") if s is not None]
    except ParseError as exc:
        raise UnsafeSQLError(f"Could not parse SQL statement: {exc}") from exc

    if len(statements) != 1:
        raise UnsafeSQLError(
            f"Expected exactly 1 SQL statement, found {len(statements)}."
        )
    return statements[0]


def validate_read_only_select(sql: str) -> exp.Expr:
    """Validate that SQL is a single read-only SELECT (or set operation of SELECTs).

    Rejects DDL, DML, utility commands, multiple statements, and writable CTEs.
    """
    stmt = parse_single_statement(sql)

    if not isinstance(stmt, _ALLOWED_ROOT_TYPES):
        raise UnsafeSQLError(
            f"Only read-only SELECT statements are allowed; got {type(stmt).__name__}."
        )

    for forbidden in _FORBIDDEN_ANYWHERE:
        if stmt.find(forbidden) is not None:
            raise UnsafeSQLError(
                f"Statement contains forbidden {forbidden.__name__} operation."
            )

    # Reject SELECT ... INTO which creates a table in PostgreSQL.
    if stmt.find(exp.Into) is not None:
        raise UnsafeSQLError("SELECT INTO statements are not allowed.")

    # Reject row-locking clauses (FOR UPDATE / FOR SHARE).
    if stmt.find(exp.Lock) is not None:
        raise UnsafeSQLError("SELECT ... FOR UPDATE/SHARE locking clauses are not allowed.")

    return stmt


def verify_read_only_session(conn: Any) -> bool:
    """Return True if the active PostgreSQL session has default_transaction_read_only = on."""
    with conn.cursor() as cur:
        cur.execute("SHOW default_transaction_read_only")
        row = cur.fetchone()
    return bool(row and str(row[0]).strip().lower() == "on")
