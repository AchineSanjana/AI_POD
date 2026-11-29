-- Additive migration for existing billing databases. Keeps all Paddle records.
CREATE TABLE IF NOT EXISTS paddle_plan_changes (
    tenant_id VARCHAR(64) PRIMARY KEY,
    subscription_id TEXT NOT NULL REFERENCES paddle_subscriptions(subscription_id),
    from_plan_code VARCHAR(16) NOT NULL,
    from_price_id TEXT NOT NULL,
    to_plan_code VARCHAR(16) NOT NULL,
    to_price_id TEXT NOT NULL,
    effective_at TIMESTAMPTZ NOT NULL,
    state VARCHAR(16) NOT NULL CHECK (state IN ('preparing', 'pending', 'effective', 'cancelled', 'failed')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_paddle_plan_changes_due ON paddle_plan_changes (state, effective_at);
