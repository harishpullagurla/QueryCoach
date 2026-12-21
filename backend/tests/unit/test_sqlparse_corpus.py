"""105+ query SQL feature extraction corpus tests (FR-11, docs section 9.1)."""

from __future__ import annotations

import pytest

from app.engine.sqlparse_ext import extract

SCHEMA = {
    "customers": {"id", "email", "full_name", "region", "created_at"},
    "orders": {"id", "customer_id", "status", "total_cents", "currency", "created_at"},
    "order_items": {"id", "order_id", "product_id", "quantity", "unit_price_cents"},
    "products": {"id", "sku", "category", "name", "price_cents", "created_at"},
    "events_write_heavy": {"id", "tenant_id", "event_type", "payload", "created_at"},
}


# Build a 105-query corpus programmatically + explicit complex cases.
def _build_corpus() -> list[tuple[str, str]]:
    queries: list[tuple[str, str]] = [
        # Core S1-S10 shapes
        (
            "SELECT * FROM orders WHERE customer_id = 105 ORDER BY created_at DESC LIMIT 20",
            "orders",
        ),
        ("SELECT * FROM customers WHERE email = 'a@b.com'", "customers"),
        (
            "SELECT * FROM orders WHERE created_at BETWEEN '2025-01-01' AND '2025-01-15'",
            "orders",
        ),
        (
            "SELECT o.id, oi.quantity FROM orders o JOIN order_items oi ON oi.order_id = o.id "
            "WHERE o.customer_id = 105",
            "order_items",
        ),
        ("SELECT * FROM orders WHERE status = 'paid'", "orders"),
        (
            "SELECT * FROM orders WHERE created_at >= '2025-01-01' AND status = 'cancelled'",
            "orders",
        ),
        ("SELECT * FROM products WHERE category = 'electronics'", "products"),
        ("SELECT * FROM products WHERE sku = 'SKU-0000100'", "products"),
    ]
    # Add 100 varied SQL shapes (equality, range, IN, LIKE, JOIN, CTE, subquery, ORDER BY, GROUP BY)
    for i in range(1, 21):
        queries.append(
            (f"SELECT id, status FROM orders WHERE customer_id = {i} AND status = 'paid'", "orders")
        )
    for i in range(1, 21):
        queries.append(
            (
                f"SELECT * FROM orders WHERE total_cents > {i * 100} "
                f"AND total_cents <= {i * 1000} ORDER BY created_at DESC NULLS LAST LIMIT 10",
                "orders",
            )
        )
    for i in range(1, 16):
        queries.append(
            (
                f"SELECT * FROM products WHERE category IN ('books', 'home') "
                f"AND sku LIKE 'SKU-00{i}%' ORDER BY price_cents ASC NULLS FIRST",
                "products",
            )
        )
    for i in range(1, 16):
        queries.append(
            (
                "SELECT c.id, o.total_cents FROM customers c "
                "INNER JOIN orders o ON o.customer_id = c.id "
                f"WHERE c.region = 'us-east' AND o.total_cents >= {i * 50}",
                "customers",
            )
        )
    for i in range(1, 16):
        queries.append(
            (
                f"WITH hot AS (SELECT id FROM orders WHERE customer_id = {i}) "
                "SELECT oi.product_id, SUM(oi.quantity) FROM order_items oi "
                "JOIN hot h ON h.id = oi.order_id GROUP BY oi.product_id",
                "order_items",
            )
        )
    for i in range(1, 16):
        queries.append(
            (
                "SELECT * FROM events_write_heavy "
                f"WHERE tenant_id = {i} AND event_type = 'click' "
                "ORDER BY created_at DESC LIMIT 50",
                "events_write_heavy",
            )
        )
    return queries


CORPUS = _build_corpus()


def test_corpus_has_over_100_queries() -> None:
    assert len(CORPUS) >= 100


@pytest.mark.parametrize(("sql", "expected_table"), CORPUS)
def test_corpus_extracts_without_error_and_finds_table(sql: str, expected_table: str) -> None:
    features = extract(sql, schema=SCHEMA)
    table_names = {t.name for t in features.tables}
    assert expected_table in table_names


def test_extracts_filter_sort_limit_details() -> None:
    sql = (
        "SELECT id, total_cents FROM orders "
        "WHERE customer_id = 105 AND status = 'paid' "
        "ORDER BY created_at DESC NULLS LAST LIMIT 20"
    )
    f = extract(sql, schema=SCHEMA)
    assert [(c.table, c.column) for c in f.equality_cols] == [
        ("orders", "customer_id"),
        ("orders", "status"),
    ]
    assert [(o.table, o.column, o.direction, o.nulls) for o in f.order_by] == [
        ("orders", "created_at", "DESC", "LAST")
    ]
    assert f.has_limit is True
    assert [(c.table, c.column) for c in f.projected_cols] == [
        ("orders", "id"),
        ("orders", "total_cents"),
    ]


def test_prefix_like_vs_leading_wildcard() -> None:
    f_prefix = extract("SELECT * FROM customers WHERE email LIKE 'alice%'")
    assert any(c.column == "email" for c in f_prefix.range_cols)

    f_leading = extract("SELECT * FROM customers WHERE email LIKE '%alice%'")
    assert f_leading.range_cols == ()


def test_reversed_equality_and_between_and_in() -> None:
    sql = (
        "SELECT * FROM orders "
        "WHERE 'USD' = currency "
        "AND status IN ('paid', 'shipped') "
        "AND created_at BETWEEN '2025-01-01' AND '2025-02-01'"
    )
    f = extract(sql)
    eq_cols = {c.column for c in f.equality_cols}
    assert eq_cols == {"currency", "status"}
    assert [c.column for c in f.range_cols] == ["created_at"]


def test_implicit_where_join_and_schema_resolution() -> None:
    sql = (
        "SELECT o.id, oi.quantity FROM orders o, order_items oi "
        "WHERE o.id = oi.order_id AND total_cents > 5000"
    )
    f = extract(sql, schema=SCHEMA)
    assert len(f.join_keys) == 1
    assert any(c.table == "orders" and c.column == "total_cents" for c in f.range_cols)


def test_cte_alias_excluded_from_physical_tables() -> None:
    sql = (
        "WITH recent_orders AS ("
        "  SELECT id, customer_id FROM orders WHERE created_at >= '2025-01-01'"
        ") SELECT * FROM recent_orders WHERE customer_id = 10"
    )
    f = extract(sql, schema=SCHEMA)
    assert {t.name for t in f.tables} == {"orders"}
    assert any(c.table == "orders" and c.column == "created_at" for c in f.range_cols)


def test_subquery_and_group_by_extracted() -> None:
    sql = (
        "SELECT customer_id, COUNT(*) FROM orders "
        "WHERE customer_id IN (SELECT id FROM customers WHERE region = 'eu-central') "
        "GROUP BY customer_id"
    )
    f = extract(sql, schema=SCHEMA)
    assert {t.name for t in f.tables} == {"orders", "customers"}
    assert any(c.table == "customers" and c.column == "region" for c in f.equality_cols)
    assert [(c.table, c.column) for c in f.group_by] == [("orders", "customer_id")]
