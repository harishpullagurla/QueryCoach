#!/bin/bash
set -euo pipefail

SCALE="${DEMO_DATASET_SCALE:-dev}"

if [ "$SCALE" = "full" ]; then
    NUM_CUSTOMERS=1000000
    NUM_PRODUCTS=50000
    NUM_ORDERS=5000000
    NUM_ORDER_ITEMS=15000000
    NUM_EVENTS=1000000
    HOT_CUSTOMERS=100
else
    # Dev scale (~100k orders) with realistic row width & skew so S1 decisively
    # prefers (customer_id, created_at DESC) over a sequential scan.
    NUM_CUSTOMERS=20000
    NUM_PRODUCTS=10000
    NUM_ORDERS=100000
    NUM_ORDER_ITEMS=300000
    NUM_EVENTS=100000
    HOT_CUSTOMERS=20
fi

echo "Seeding demo database with scale='${SCALE}' (orders=${NUM_ORDERS}, items=${NUM_ORDER_ITEMS})..."

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    SELECT setseed(0.42);

    INSERT INTO customers (email, full_name, region, created_at)
    SELECT
        'user_' || gs || '@example.com',
        'Customer ' || gs,
        (ARRAY['us-east', 'us-west', 'eu-central', 'ap-south'])[1 + (gs % 4)],
        TIMESTAMPTZ '2023-01-01 00:00:00+00' + ((gs % 730) || ' days')::interval
    FROM generate_series(1, ${NUM_CUSTOMERS}) AS gs;

    INSERT INTO products (sku, category, name, price_cents, created_at)
    SELECT
        'SKU-' || lpad(gs::text, 7, '0'),
        (ARRAY['electronics', 'books', 'home', 'apparel', 'sports'])[1 + (gs % 5)],
        'Product ' || gs,
        500 + (gs % 25000),
        TIMESTAMPTZ '2023-01-01 00:00:00+00' + ((gs % 730) || ' days')::interval
    FROM generate_series(1, ${NUM_PRODUCTS}) AS gs;

    -- Skewed customer_id: 10% of orders go to hot customers (1..HOT_CUSTOMERS),
    -- 90% are spread across the remaining customers so a typical customer_id (e.g. 105)
    -- matches only a tiny fraction of rows.
    INSERT INTO orders (customer_id, status, total_cents, currency, shipping_address, notes, created_at)
    SELECT
        CASE
            WHEN random() < 0.10
                THEN 1 + floor(random() * ${HOT_CUSTOMERS})::bigint
            ELSE ${HOT_CUSTOMERS} + 1 + floor(random() * (${NUM_CUSTOMERS} - ${HOT_CUSTOMERS}))::bigint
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
        FROM generate_series(1, ${NUM_ORDERS}) AS gs
    ) s;

    INSERT INTO order_items (order_id, product_id, quantity, unit_price_cents)
    SELECT
        1 + ((gs - 1) % ${NUM_ORDERS}),
        1 + floor(random() * ${NUM_PRODUCTS})::bigint,
        1 + floor(random() * 5)::int,
        500 + floor(random() * 20000)::int
    FROM generate_series(1, ${NUM_ORDER_ITEMS}) AS gs;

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
    FROM generate_series(1, ${NUM_EVENTS}) AS gs;

    ANALYZE;
EOSQL

# Run sample queries a few times so pg_stat_statements is populated immediately.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    SELECT pg_stat_statements_reset();
    SELECT * FROM orders WHERE customer_id = 105 ORDER BY created_at DESC LIMIT 20;
    SELECT * FROM orders WHERE customer_id = 205 ORDER BY created_at DESC LIMIT 20;
    SELECT * FROM orders WHERE customer_id = 305 ORDER BY created_at DESC LIMIT 20;
    SELECT * FROM customers WHERE email = 'user_500@example.com';
    SELECT * FROM orders WHERE created_at BETWEEN '2025-01-01' AND '2025-01-15';
    SELECT o.id, o.total_cents, oi.quantity
      FROM orders o
      JOIN order_items oi ON oi.order_id = o.id
     WHERE o.customer_id = 105;
    SELECT * FROM orders WHERE status = 'paid' LIMIT 50;
    SELECT * FROM tiny_lookup WHERE code = 'CODE_0100';
EOSQL

echo "Demo database seeding complete."
