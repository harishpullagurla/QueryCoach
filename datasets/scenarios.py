"""Canonical S1-S10 correctness scenarios from project documentation section 9.2."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Scenario:
    id: str
    name: str
    sql: str
    expected_table: str
    expected_columns: tuple[str, ...]
    expected_verdict: str  # recommended | optional | not_recommended | already_indexed | pruned
    notes: str


SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        id="S1",
        name="Filter plus sort plus limit",
        sql="SELECT * FROM orders WHERE customer_id = 105 ORDER BY created_at DESC LIMIT 20",
        expected_table="orders",
        expected_columns=("customer_id", "created_at DESC"),
        expected_verdict="recommended",
        notes="Classic composite filter+sort index avoids Seq Scan and explicit Sort.",
    ),
    Scenario(
        id="S2",
        name="Single equality filter",
        sql="SELECT * FROM customers WHERE email = 'user_500@example.com'",
        expected_table="customers",
        expected_columns=("email",),
        expected_verdict="recommended",
        notes="High-selectivity equality lookup.",
    ),
    Scenario(
        id="S3",
        name="Range filter",
        sql=(
            "SELECT * FROM orders "
            "WHERE created_at BETWEEN '2025-01-01 00:00:00+00' AND '2025-01-15 00:00:00+00'"
        ),
        expected_table="orders",
        expected_columns=("created_at",),
        expected_verdict="recommended",
        notes="Narrow date range over ~2% of rows.",
    ),
    Scenario(
        id="S4",
        name="Join",
        sql=(
            "SELECT o.id, o.total_cents, oi.quantity "
            "FROM orders o JOIN order_items oi ON oi.order_id = o.id "
            "WHERE o.customer_id = 105"
        ),
        expected_table="order_items",
        expected_columns=("order_id",),
        expected_verdict="recommended",
        notes="Unindexed child FK side benefits from index on order_items(order_id).",
    ),
    Scenario(
        id="S5",
        name="Low selectivity",
        sql="SELECT * FROM orders WHERE status = 'paid'",
        expected_table="orders",
        expected_columns=("status",),
        expected_verdict="not_recommended",
        notes="90% of rows match; planner prefers Seq Scan and ignores index.",
    ),
    Scenario(
        id="S6",
        name="Tiny table",
        sql="SELECT * FROM tiny_lookup WHERE code = 'CODE_0100'",
        expected_table="tiny_lookup",
        expected_columns=("code",),
        expected_verdict="not_recommended",
        notes="500-row table is below threshold; Seq Scan is already cheap.",
    ),
    Scenario(
        id="S7",
        name="Already indexed",
        sql="SELECT * FROM products WHERE sku = 'SKU-0000100'",
        expected_table="products",
        expected_columns=("sku",),
        expected_verdict="already_indexed",
        notes="idx_products_sku already covers this lookup.",
    ),
    Scenario(
        id="S8",
        name="Write-heavy table",
        sql=(
            "SELECT * FROM events_write_heavy "
            "WHERE tenant_id = 42 ORDER BY created_at DESC LIMIT 50"
        ),
        expected_table="events_write_heavy",
        expected_columns=("tenant_id", "created_at DESC"),
        expected_verdict="optional",
        notes="Under heavy write ratio, trade-off is surfaced as optional.",
    ),
    Scenario(
        id="S9",
        name="Wrong column order trap",
        sql=(
            "SELECT * FROM orders "
            "WHERE created_at >= '2025-01-01 00:00:00+00' AND status = 'cancelled'"
        ),
        expected_table="orders",
        expected_columns=("status", "created_at"),
        expected_verdict="recommended",
        notes="Equality column must come before range column in B-tree composite.",
    ),
    Scenario(
        id="S10",
        name="Redundant candidate",
        sql="SELECT * FROM products WHERE category = 'electronics'",
        expected_table="products",
        expected_columns=("category",),
        expected_verdict="pruned",
        notes="Prefix of existing idx_products_category_created(category, created_at).",
    ),
)
