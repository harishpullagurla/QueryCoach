"""Deterministic dataset generator CLI for QueryCoach demo and benchmark runs.

Usage:
    python datasets/generate.py --scale dev --output tmp/dev_seed.sql
    python datasets/generate.py --scale full --dsn postgresql://postgres:pass@localhost:5433/demo_ecommerce
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ScaleConfig:
    name: str
    customers: int
    products: int
    orders: int
    order_items: int
    events: int
    hot_customers: int


SCALES: dict[str, ScaleConfig] = {
    "dev": ScaleConfig(
        name="dev",
        customers=20_000,
        products=10_000,
        orders=100_000,
        order_items=300_000,
        events=100_000,
        hot_customers=20,
    ),
    "full": ScaleConfig(
        name="full",
        customers=1_000_000,
        products=50_000,
        orders=5_000_000,
        order_items=15_000_000,
        events=1_000_000,
        hot_customers=100,
    ),
}


def build_seed_sql(cfg: ScaleConfig, seed: float = 0.42) -> str:
    """Return idempotent-safe SQL that populates a fresh schema created by 02_schema.sql."""
    return f"""-- QueryCoach deterministic dataset (scale={cfg.name}, seed={seed})
SELECT setseed({seed});

TRUNCATE TABLE order_items, orders, events_write_heavy, tiny_lookup, products, customers RESTART IDENTITY CASCADE;

INSERT INTO customers (email, full_name, region, created_at)
SELECT
    'user_' || gs || '@example.com',
    'Customer ' || gs,
    (ARRAY['us-east', 'us-west', 'eu-central', 'ap-south'])[1 + (gs % 4)],
    TIMESTAMPTZ '2023-01-01 00:00:00+00' + ((gs % 730) || ' days')::interval
FROM generate_series(1, {cfg.customers}) AS gs;

INSERT INTO products (sku, category, name, price_cents, created_at)
SELECT
    'SKU-' || lpad(gs::text, 7, '0'),
    (ARRAY['electronics', 'books', 'home', 'apparel', 'sports'])[1 + (gs % 5)],
    'Product ' || gs,
    500 + (gs % 25000),
    TIMESTAMPTZ '2023-01-01 00:00:00+00' + ((gs % 730) || ' days')::interval
FROM generate_series(1, {cfg.products}) AS gs;

INSERT INTO orders (customer_id, status, total_cents, currency, shipping_address, notes, created_at)
SELECT
    CASE
        WHEN random() < 0.10
            THEN 1 + floor(random() * {cfg.hot_customers})::bigint
        ELSE {cfg.hot_customers} + 1 + floor(random() * ({cfg.customers} - {cfg.hot_customers}))::bigint
    END,
    CASE
        WHEN r < 0.90 THEN 'paid'
        WHEN r < 0.95 THEN 'pending'
        WHEN r < 0.98 THEN 'shipped'
        ELSE 'cancelled'
    END,
    1000 + floor(random() * 50000)::int,
    'USD',
    gs || ' Market Street, Suite ' || (gs % 500) || ', San Francisco, CA 94105, United States',
    repeat('order-note-' || (gs % 97) || ' ', 6),
    TIMESTAMPTZ '2024-01-01 00:00:00+00' + (random() * 730 * 86400) * interval '1 second'
FROM (
    SELECT gs, random() AS r
    FROM generate_series(1, {cfg.orders}) AS gs
) s;

INSERT INTO order_items (order_id, product_id, quantity, unit_price_cents)
SELECT
    1 + ((gs - 1) % {cfg.orders}),
    1 + floor(random() * {cfg.products})::bigint,
    1 + floor(random() * 5)::int,
    500 + floor(random() * 20000)::int
FROM generate_series(1, {cfg.order_items}) AS gs;

INSERT INTO tiny_lookup (code, label, active)
SELECT
    'CODE_' || lpad(gs::text, 4, '0'),
    'Lookup label ' || gs,
    (gs % 2 = 0)
FROM generate_series(1, 500) AS gs;

INSERT INTO events_write_heavy (tenant_id, event_type, payload, created_at)
SELECT
    1 + (gs % 1000),
    (ARRAY['click', 'view', 'purchase', 'signup'])[1 + (gs % 4)],
    repeat('payload-' || (gs % 31) || '-', 8),
    TIMESTAMPTZ '2025-01-01 00:00:00+00' + (random() * 365 * 86400) * interval '1 second'
FROM generate_series(1, {cfg.events}) AS gs;

ANALYZE;
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate QueryCoach demo dataset.")
    parser.add_argument(
        "--scale",
        choices=sorted(SCALES.keys()),
        default="dev",
        help="Dataset size preset: 'dev' (~100k orders) or 'full' (5M orders / 15M items).",
    )
    parser.add_argument(
        "--seed",
        type=float,
        default=0.42,
        help="Deterministic PostgreSQL setseed() value in [-1.0, 1.0].",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Write generated SQL script to this path.",
    )
    parser.add_argument(
        "--dsn",
        type=str,
        default=None,
        help="Optional PostgreSQL DSN to execute the seed directly via psycopg.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = SCALES[args.scale]
    sql = build_seed_sql(cfg, seed=args.seed)

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(sql, encoding="utf-8")
        print(f"Wrote {args.scale} seed SQL to {args.output}")

    if args.dsn is not None:
        import psycopg  # local import so SQL generation has zero extra deps

        with psycopg.connect(args.dsn, autocommit=True) as conn:
            conn.execute(sql)
        print(f"Loaded {args.scale} dataset into target database.")

    if args.output is None and args.dsn is None:
        print(sql)


if __name__ == "__main__":
    main()
