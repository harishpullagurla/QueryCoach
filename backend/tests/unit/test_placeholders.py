"""Unit tests for PostgreSQL-aware positional placeholder scanning and binding."""

from __future__ import annotations

import pytest

from app.engine.placeholders import (
    bind_positional_params,
    has_placeholders,
    max_placeholder_index,
    scan_placeholders,
)


def test_ignores_strings_escapes_identifiers_comments_and_dollar_quotes() -> None:
    sql = """
    SELECT "$1", '$2', E'it\\'s $3', $$body $4$$, $tag$nested $5$tag$
    -- comment $6
    /* outer /* nested $7 */ still comment $8 */
    FROM orders
    WHERE customer_id = $1 AND status = $2
    """
    occs = scan_placeholders(sql)
    assert [o.index for o in occs] == [1, 2]
    assert max_placeholder_index(sql) == 2
    assert has_placeholders(sql) is True


def test_handles_repeated_and_reordered_placeholders() -> None:
    sql = "SELECT * FROM orders WHERE updated_at >= $2 OR customer_id = $1 OR owner_id = $1"
    bound_sql, bound_params = bind_positional_params(sql, [105, "2025-01-01"])
    assert bound_sql == (
        "SELECT * FROM orders WHERE updated_at >= %s OR customer_id = %s OR owner_id = %s"
    )
    assert bound_params == ("2025-01-01", 105, 105)


def test_no_placeholders_returns_original_sql() -> None:
    sql = "SELECT * FROM orders WHERE customer_id = 105"
    assert has_placeholders(sql) is False
    assert max_placeholder_index(sql) == 0
    assert bind_positional_params(sql, [105]) == (sql, ())


def test_missing_parameter_raises_clear_error() -> None:
    with pytest.raises(ValueError, match="references \\$2"):
        bind_positional_params("SELECT * FROM orders WHERE a = $1 AND b = $2", [105])
