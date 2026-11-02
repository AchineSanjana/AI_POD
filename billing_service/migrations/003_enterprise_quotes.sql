-- Add Enterprise quote support without removing existing billing records.
ALTER TABLE paddle_checkout_intents
    DROP CONSTRAINT IF EXISTS paddle_checkout_intents_plan_code_check;
ALTER TABLE paddle_checkout_intents
    ADD CONSTRAINT paddle_checkout_intents_plan_code_check
    CHECK (plan_code IN ('starter', 'growth', 'scale', 'enterprise'));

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
