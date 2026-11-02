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

-- Random intent IDs bind browser checkouts to one owner and one catalog price.
CREATE TABLE IF NOT EXISTS paddle_checkout_intents (
    intent_id UUID PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    plan_code VARCHAR(16) NOT NULL CHECK (plan_code IN ('starter', 'growth', 'scale', 'enterprise')),
    price_id VARCHAR(40) NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    transaction_id VARCHAR(40) UNIQUE,
    subscription_id VARCHAR(40) UNIQUE,
    last_event_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_paddle_intents_tenant ON paddle_checkout_intents (tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS paddle_webhook_events (
    event_id VARCHAR(40) PRIMARY KEY,
    event_type VARCHAR(80) NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Paddle state mirrors. Email may be null when a subscription event arrives
-- before customer.created; a later customer event fills it in.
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

-- Enterprise requests and negotiated, customer-specific Paddle prices are
-- permanent audit records. A quote is never created by the buyer.
CREATE TABLE IF NOT EXISTS enterprise_requests (
    request_id UUID PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    company_name TEXT NOT NULL,
    contact_email TEXT NOT NULL,
    requirements TEXT NOT NULL,
    status VARCHAR(16) NOT NULL CHECK (status IN ('requested', 'offered', 'accepted')),
    price_id TEXT UNIQUE,
    product_id TEXT,
    amount_minor TEXT,
    currency_code VARCHAR(3),
    billing_interval VARCHAR(5) CHECK (billing_interval IN ('month', 'year')),
    included_personalized BIGINT CHECK (included_personalized > 0),
    included_events BIGINT CHECK (included_events > 0),
    rate_limit_rpm INT CHECK (rate_limit_rpm > 0),
    expires_at TIMESTAMPTZ,
    subscription_id TEXT UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_enterprise_requests_tenant ON enterprise_requests (tenant_id, created_at DESC);
