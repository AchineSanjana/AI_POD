-- Additive migration for an existing billing database. Preserves all rows.
CREATE TABLE IF NOT EXISTS paddle_customers (
    customer_id TEXT PRIMARY KEY,
    email TEXT,
    last_event_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_paddle_customers_email ON paddle_customers (email);

CREATE TABLE IF NOT EXISTS paddle_subscriptions (
    subscription_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES paddle_customers(customer_id),
    tenant_id VARCHAR(64),
    status TEXT NOT NULL,
    price_id TEXT NOT NULL,
    product_id TEXT NOT NULL,
    scheduled_change_action TEXT,
    scheduled_change_at TIMESTAMPTZ,
    period_start TIMESTAMPTZ,
    period_end TIMESTAMPTZ,
    last_event_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_paddle_subscriptions_customer ON paddle_subscriptions (customer_id);
CREATE INDEX IF NOT EXISTS idx_paddle_subscriptions_tenant ON paddle_subscriptions (tenant_id);
