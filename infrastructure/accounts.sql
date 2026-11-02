-- Apply once to the dedicated account PostgreSQL database before API deployment.
CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    tenant_id TEXT NOT NULL UNIQUE,
    record_json TEXT NOT NULL
);
