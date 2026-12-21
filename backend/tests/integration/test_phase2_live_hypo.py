"""Live HypoPG screening integration tests against demo-target (scenarios S1-S10)."""

from __future__ import annotations

import os

import psycopg
import pytest

from app.engine.candidates import generate
from app.engine.hypo import evaluate
from app.engine.metadata import (
    fetch_column_stats,
    fetch_existing_indexes,
    fetch_table_columns,
)
from app.engine.sqlparse_ext import extract

DEMO_DSN = os.getenv(
    "DEMO_TARGET_RO_DSN",
    "postgresql://querycoach:querycoach_demo_pass@127.0.0.1:5433/demo_ecommerce",
)


def _screen_sql(conn: psycopg.Connection, sql: str):  # type: ignore[no-untyped-def]
    features = extract(sql)
    tables = [t.name for t in features.tables]
    schema = fetch_table_columns(conn, tables)
    features = extract(sql, schema=schema)
    stats = fetch_column_stats(conn, tables)
    existing = fetch_existing_indexes(conn, tables)
    batch = generate(features, stats=stats, existing=existing)
    shortlist, results, baseline = evaluate(conn, sql, batch.candidates)
    return batch, shortlist, results, baseline


@pytest.mark.integration
def test_s1_filter_sort_limit_recommends_composite() -> None:
    sql = "SELECT * FROM orders WHERE customer_id = 105 ORDER BY created_at DESC LIMIT 20"
    with psycopg.connect(DEMO_DSN) as conn:
        _batch, shortlist, _results, _baseline = _screen_sql(conn, sql)
        assert len(shortlist) >= 1
        top = shortlist[0]
        assert top.candidate.table_name == "orders"
        assert top.cost_reduction_pct >= 90.0
        # Top candidate contains customer_id leading
        assert top.candidate.columns[0].name == "customer_id"
        # Ensure zero leaked hypothetical indexes
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM hypopg_list_indexes")
            assert cur.fetchone() == (0,)


@pytest.mark.integration
def test_s2_single_equality_filter() -> None:
    sql = "SELECT * FROM customers WHERE email = 'user_500@example.com'"
    with psycopg.connect(DEMO_DSN) as conn:
        _batch, shortlist, _results, _baseline = _screen_sql(conn, sql)
        assert shortlist
        assert shortlist[0].candidate.table_name == "customers"
        assert [c.name for c in shortlist[0].candidate.columns] == ["email"]


@pytest.mark.integration
def test_s3_range_filter() -> None:
    sql = (
        "SELECT * FROM orders "
        "WHERE created_at BETWEEN '2025-01-01 00:00:00+00' AND '2025-01-15 00:00:00+00'"
    )
    with psycopg.connect(DEMO_DSN) as conn:
        _batch, shortlist, _results, _baseline = _screen_sql(conn, sql)
        assert shortlist
        assert shortlist[0].candidate.table_name == "orders"
        assert [c.name for c in shortlist[0].candidate.columns] == ["created_at"]


@pytest.mark.integration
def test_s4_join_recommends_child_fk_index() -> None:
    sql = (
        "SELECT o.id, o.total_cents, oi.quantity "
        "FROM orders o JOIN order_items oi ON oi.order_id = o.id "
        "WHERE o.customer_id = 105"
    )
    with psycopg.connect(DEMO_DSN) as conn:
        _batch, shortlist, _results, _baseline = _screen_sql(conn, sql)
        assert shortlist
        cand_cols = {
            (r.candidate.table_name, tuple(c.name for c in r.candidate.columns))
            for r in shortlist
        }
        assert ("order_items", ("order_id",)) in cand_cols


@pytest.mark.integration
def test_s5_low_selectivity_screened_out() -> None:
    sql = "SELECT * FROM orders WHERE status = 'paid'"
    with psycopg.connect(DEMO_DSN) as conn:
        _batch, shortlist, results, _baseline = _screen_sql(conn, sql)
        assert shortlist == []
        assert results
        assert results[0].passed is False
        assert results[0].index_used is False


@pytest.mark.integration
def test_s7_and_s10_pruned_before_screening() -> None:
    with psycopg.connect(DEMO_DSN) as conn:
        b7, s7, _r7, _base7 = _screen_sql(
            conn, "SELECT * FROM products WHERE sku = 'SKU-0000100'"
        )
        assert len(b7.pruned) == 1
        assert len(s7) == 0

        b10, s10, _r10, _base10 = _screen_sql(
            conn, "SELECT * FROM products WHERE category = 'electronics'"
        )
        assert len(b10.pruned) == 1
        assert "prefix" in (b10.pruned[0].status_reason or "").lower()
        assert len(s10) == 0


@pytest.mark.integration
def test_s9_equality_before_range() -> None:
    sql = (
        "SELECT * FROM orders "
        "WHERE created_at >= '2025-01-01 00:00:00+00' AND status = 'cancelled'"
    )
    with psycopg.connect(DEMO_DSN) as conn:
        batch, shortlist, _results, _baseline = _screen_sql(conn, sql)
        comp = [c for c in batch.candidates if c.origin_rule == "composite_eq_range"][0]
        assert [c.name for c in comp.columns] == ["status", "created_at"]
        assert shortlist
