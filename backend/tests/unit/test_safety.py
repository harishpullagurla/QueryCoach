"""Safety allow-list unit tests (FR-08, NFR-01, US-06)."""

from __future__ import annotations

import pytest

from app.engine.safety import UnsafeSQLError, validate_read_only_select


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM orders WHERE customer_id = 105",
        "SELECT o.id, oi.quantity FROM orders o JOIN order_items oi ON oi.order_id = o.id;",
        (
            "WITH recent AS (SELECT * FROM orders WHERE created_at > '2025-01-01') "
            "SELECT * FROM recent"
        ),
        (
            "SELECT id FROM orders WHERE status = 'paid' "
            "UNION SELECT id FROM orders WHERE status = 'new'"
        ),
        (
            "SELECT id FROM orders WHERE customer_id IN "
            "(SELECT id FROM customers WHERE region = 'us-east')"
        ),
        "SELECT id FROM orders INTERSECT SELECT order_id FROM order_items",
    ],
)
def test_allows_read_only_select(sql: str) -> None:
    stmt = validate_read_only_select(sql)
    assert stmt is not None


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "   ",
        "DROP TABLE orders",
        "CREATE INDEX idx_x ON orders (customer_id)",
        "INSERT INTO orders (customer_id) VALUES (1)",
        "UPDATE orders SET status = 'paid' WHERE id = 1",
        "DELETE FROM orders WHERE id = 1",
        "TRUNCATE TABLE orders",
        "ALTER TABLE orders ADD COLUMN foo text",
        "GRANT SELECT ON orders TO public",
        "SET work_mem = '1GB'",
        "COPY orders TO '/tmp/orders.csv'",
        "SELECT * FROM orders; DROP TABLE orders;",
        "WITH d AS (DELETE FROM orders RETURNING id) SELECT * FROM d",
        "WITH i AS (INSERT INTO customers (email) VALUES ('a@b.com') RETURNING id) SELECT * FROM i",
        "SELECT * INTO new_orders FROM orders",
        "SELECT * FROM orders WHERE id = 1 FOR UPDATE",
        "SELECT * FROM (((",
    ],
)
def test_rejects_unsafe_or_multi_statement_sql(sql: str) -> None:
    with pytest.raises(UnsafeSQLError):
        validate_read_only_select(sql)
