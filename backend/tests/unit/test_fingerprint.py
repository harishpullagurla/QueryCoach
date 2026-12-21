"""Fingerprinting and system/utility query filtering unit tests (FR-06, docs 5.1)."""

from __future__ import annotations

import pytest

from app.engine.fingerprint import fingerprint, is_system_or_utility_query


def test_groups_numeric_and_string_literal_variants() -> None:
    fp1 = fingerprint("SELECT * FROM orders WHERE customer_id = 105 AND status = 'paid'")
    fp2 = fingerprint("SELECT * FROM orders WHERE customer_id = 9999 AND status = 'cancelled'")
    assert fp1.hash == fp2.hash
    assert "$1" in fp1.normalized_sql
    assert "$2" in fp1.normalized_sql
    assert "105" not in fp1.normalized_sql
    assert "paid" not in fp1.normalized_sql


def test_groups_negative_numbers_and_in_lists() -> None:
    fp1 = fingerprint("SELECT * FROM accounts WHERE balance < -10 AND id IN (1, 2, 3)")
    fp2 = fingerprint("SELECT * FROM accounts WHERE balance < -999 AND id IN (42, 99)")
    assert fp1.hash == fp2.hash


def test_ignores_comments_and_whitespace() -> None:
    fp1 = fingerprint("/* endpoint=/orders */ SELECT * FROM orders WHERE customer_id = 1;")
    fp2 = fingerprint("SELECT   *   FROM   orders\nWHERE customer_id = 2")
    assert fp1.hash == fp2.hash


def test_preserves_is_null_semantics() -> None:
    fp_null = fingerprint("SELECT * FROM orders WHERE deleted_at IS NULL")
    fp_eq = fingerprint("SELECT * FROM orders WHERE deleted_at = '2025-01-01'")
    assert fp_null.hash != fp_eq.hash
    assert "IS NULL" in fp_null.normalized_sql.upper()


def test_handles_existing_pg_stat_statements_placeholders() -> None:
    fp = fingerprint(
        "SELECT * FROM orders WHERE customer_id = $1 ORDER BY created_at DESC LIMIT $2"
    )
    assert "$1" in fp.normalized_sql
    assert "$2" in fp.normalized_sql
    assert "$$" not in fp.normalized_sql


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("BEGIN", True),
        ("SET statement_timeout = '30s'", True),
        ("SHOW server_version", True),
        ("SELECT * FROM pg_catalog.pg_class", True),
        ("SELECT * FROM information_schema.tables", True),
        ("SELECT * FROM pg_stat_statements", True),
        ("SELECT hypopg_reset()", True),
        ("EXPLAIN SELECT * FROM orders", True),
        ("SELECT * FROM orders WHERE customer_id = $1", False),
        ("SELECT o.id FROM orders o JOIN customers c ON c.id = o.customer_id", False),
    ],
)
def test_system_and_utility_filter(sql: str, expected: bool) -> None:
    assert is_system_or_utility_query(sql) is expected
