"""Unit tests for B-tree candidate generation, column ordering, caps, and pruning."""

from __future__ import annotations

from app.engine.candidates import generate
from app.engine.models import ColumnStat, ExistingIndex
from app.engine.sqlparse_ext import extract


def test_s1_sort_aware_composite_generated_first() -> None:
    features = extract(
        "SELECT * FROM orders WHERE customer_id = 105 ORDER BY created_at DESC LIMIT 20"
    )
    batch = generate(features)
    top = batch.candidates[0]
    assert top.table_name == "orders"
    assert [(c.name, c.direction) for c in top.columns] == [
        ("customer_id", "ASC"),
        ("created_at", "DESC"),
    ]
    assert "CREATE INDEX CONCURRENTLY" in top.ddl
    assert "DROP INDEX CONCURRENTLY" in top.rollback_ddl


def test_selectivity_orders_equality_columns_including_negative_n_distinct() -> None:
    features = extract("SELECT * FROM orders WHERE status = 'paid' AND customer_id = 42")
    stats = {
        ("orders", "status"): ColumnStat(
            "orders", "status", n_distinct=4.0, null_frac=0.0, row_estimate=100_000
        ),
        ("orders", "customer_id"): ColumnStat(
            "orders", "customer_id", n_distinct=-0.2, null_frac=0.0, row_estimate=100_000
        ),
    }
    batch = generate(features, stats=stats)
    comp = [c for c in batch.candidates if c.origin_rule == "composite_eq"][0]
    assert [c.name for c in comp.columns] == ["customer_id", "status"]


def test_s9_equality_before_range() -> None:
    features = extract(
        "SELECT * FROM orders WHERE created_at >= '2025-01-01' AND status = 'cancelled'"
    )
    batch = generate(features)
    comp = [c for c in batch.candidates if c.origin_rule == "composite_eq_range"][0]
    assert [c.name for c in comp.columns] == ["status", "created_at"]


def test_emits_both_eq_sort_and_eq_range_variants() -> None:
    features = extract(
        "SELECT * FROM orders "
        "WHERE customer_id = 5 AND total_cents > 1000 "
        "ORDER BY created_at DESC LIMIT 20"
    )
    batch = generate(features)
    rules = {c.origin_rule for c in batch.candidates}
    assert "sort_aware_composite" in rules
    assert "composite_eq_range" in rules


def test_s7_and_s10_pruning_against_existing_indexes() -> None:
    existing = [
        ExistingIndex(
            index_name="idx_products_sku",
            table_name="products",
            columns=("sku",),
            directions=("ASC",),
        ),
        ExistingIndex(
            index_name="idx_products_category_created",
            table_name="products",
            columns=("category", "created_at"),
            directions=("ASC", "ASC"),
        ),
    ]
    # S7 already indexed
    b7 = generate(extract("SELECT * FROM products WHERE sku = 'SKU-1'"), existing=existing)
    assert len(b7.candidates) == 0
    assert len(b7.pruned) == 1
    assert "idx_products_sku" in (b7.pruned[0].status_reason or "")

    # S10 redundant prefix
    b10 = generate(
        extract("SELECT * FROM products WHERE category = 'electronics'"),
        existing=existing,
    )
    assert len(b10.candidates) == 0
    assert len(b10.pruned) == 1
    assert "prefix" in (b10.pruned[0].status_reason or "").lower()


def test_caps_width_and_total_candidates_and_identifier_length() -> None:
    sql = (
        "SELECT * FROM very_long_table_name_for_testing_pg_identifier_limits "
        "WHERE col_alpha = 1 AND col_beta = 2 AND col_gamma = 3 "
        "AND col_delta = 4 AND col_epsilon = 5 AND col_zeta = 6"
    )
    batch = generate(extract(sql), max_columns=4, max_candidates=5)
    assert len(batch.candidates) <= 5
    for cand in batch.candidates:
        assert len(cand.columns) <= 4
        assert len(cand.index_name) <= 63
