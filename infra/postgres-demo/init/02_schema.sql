-- Demo e-commerce schema supporting QueryCoach correctness scenarios S1-S10.
-- Intentionally leaves orders.customer_id, orders.created_at, customers.email,
-- and order_items.order_id unindexed so QueryCoach can discover and validate them.

CREATE TABLE IF NOT EXISTS customers (
    id          BIGSERIAL PRIMARY KEY,
    email       TEXT NOT NULL,
    full_name   TEXT NOT NULL,
    region      TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS products (
    id          BIGSERIAL PRIMARY KEY,
    sku         TEXT NOT NULL,
    category    TEXT NOT NULL,
    name        TEXT NOT NULL,
    price_cents INTEGER NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- S7: already indexed single column
CREATE INDEX IF NOT EXISTS idx_products_sku ON products (sku);
-- S10: existing composite index so (category) is flagged as a redundant prefix
CREATE INDEX IF NOT EXISTS idx_products_category_created ON products (category, created_at);

CREATE TABLE IF NOT EXISTS orders (
    id               BIGSERIAL PRIMARY KEY,
    customer_id      BIGINT NOT NULL REFERENCES customers (id),
    status           TEXT NOT NULL,
    total_cents      INTEGER NOT NULL,
    currency         CHAR(3) NOT NULL DEFAULT 'USD',
    shipping_address TEXT NOT NULL,
    notes            TEXT NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS order_items (
    id               BIGSERIAL PRIMARY KEY,
    order_id         BIGINT NOT NULL REFERENCES orders (id),
    product_id       BIGINT NOT NULL REFERENCES products (id),
    quantity         INTEGER NOT NULL,
    unit_price_cents INTEGER NOT NULL
);

-- S6: tiny 500-row table where Seq Scan should beat an index
CREATE TABLE IF NOT EXISTS tiny_lookup (
    id          BIGSERIAL PRIMARY KEY,
    code        TEXT NOT NULL,
    label       TEXT NOT NULL,
    active      BOOLEAN NOT NULL DEFAULT true
);

-- S8: table used for write-heavy overhead trade-off scenario
CREATE TABLE IF NOT EXISTS events_write_heavy (
    id          BIGSERIAL PRIMARY KEY,
    tenant_id   INTEGER NOT NULL,
    event_type  TEXT NOT NULL,
    payload     TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL
);
