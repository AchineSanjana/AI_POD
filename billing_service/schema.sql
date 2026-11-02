-- Shadow usage ledger. No invoices or charges are derived from it yet.
CREATE TABLE IF NOT EXISTS usage_events (
    event_id UUID PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    metric VARCHAR(32) NOT NULL CHECK (metric IN (
        'recommendation_personalized', 'recommendation_fallback',
        'recommendation_empty', 'tracked_event'
    )),
    occurred_at TIMESTAMPTZ NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_usage_events_tenant_time
    ON usage_events (tenant_id, occurred_at);

CREATE TABLE IF NOT EXISTS daily_usage (
    tenant_id VARCHAR(64) NOT NULL,
    usage_date DATE NOT NULL,
    metric VARCHAR(32) NOT NULL CHECK (metric IN (
        'recommendation_personalized', 'recommendation_fallback',
        'recommendation_empty', 'tracked_event'
    )),
    total BIGINT NOT NULL DEFAULT 0 CHECK (total >= 0),
    PRIMARY KEY (tenant_id, usage_date, metric)
);

-- Explicit operator-provisioned policy. Prices and payment state are not
-- inferred from these limits. Billing periods use UTC calendar dates and the
-- exclusive period_end boundary, matching daily_usage aggregation.
CREATE TABLE IF NOT EXISTS tenant_entitlements (
    tenant_id VARCHAR(64) PRIMARY KEY,
    plan_code VARCHAR(32) NOT NULL,
    status VARCHAR(24) NOT NULL CHECK (status IN ('trialing', 'active', 'past_due', 'suspended')),
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    included_personalized BIGINT NOT NULL CHECK (included_personalized >= 0),
    included_events BIGINT NOT NULL CHECK (included_events >= 0),
    rate_limit_rpm INT NOT NULL CHECK (rate_limit_rpm > 0),
    allow_overage BOOLEAN NOT NULL DEFAULT FALSE,
    spend_cap_usd_cents BIGINT CHECK (spend_cap_usd_cents IS NULL OR spend_cap_usd_cents >= 0),
    revision BIGINT NOT NULL DEFAULT 1,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT valid_entitlement_period CHECK (period_end > period_start)
);

-- Each business has an isolated tenant. All businesses under one account
-- consume the owner's included usage and share its package status.
CREATE TABLE IF NOT EXISTS billing_account_tenants (
    tenant_id VARCHAR(64) PRIMARY KEY,
    billing_account_id VARCHAR(64) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_billing_account_tenants_owner
    ON billing_account_tenants (billing_account_id);

-- One immutable self-service evaluation per company, independent of API keys.
CREATE TABLE IF NOT EXISTS trial_grants (
    tenant_id VARCHAR(64) PRIMARY KEY,
    grant_id UUID NOT NULL UNIQUE,
    package_preference VARCHAR(16) NOT NULL CHECK (package_preference IN ('starter', 'growth')),
    started_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT valid_trial_window CHECK (expires_at > started_at)
);

-- Sandbox checkout intents belong to one owner. No entitlement is granted by
-- redirect alone; only a verified PayHere server notification can activate it.
CREATE TABLE IF NOT EXISTS payhere_checkout_orders (
    order_id VARCHAR(80) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    plan_code VARCHAR(16) NOT NULL CHECK (plan_code IN ('starter', 'growth')),
    amount NUMERIC(12, 2) NOT NULL CHECK (amount > 0),
    currency VARCHAR(3) NOT NULL DEFAULT 'LKR',
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    subscription_id VARCHAR(128),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_payhere_checkout_tenant ON payhere_checkout_orders (tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS payhere_notifications (
    event_key CHAR(64) PRIMARY KEY,
    order_id VARCHAR(80) NOT NULL REFERENCES payhere_checkout_orders(order_id),
    payment_id VARCHAR(128),
    message_type VARCHAR(64),
    status_code VARCHAR(8) NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
