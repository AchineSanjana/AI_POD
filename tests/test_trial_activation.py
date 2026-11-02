"""The private billing API grants a tenant one idempotent free evaluation."""

from contextlib import nullcontext

from fastapi.testclient import TestClient

from billing_service.app import app


class Cursor:
    def __init__(self, one=None, many=None):
        self.one = one
        self.many = many or []

    def fetchone(self):
        return self.one

    def fetchall(self):
        return self.many


class TrialConnection:
    def __init__(self):
        self.grant = None
        self.policy = None

    def transaction(self):
        return nullcontext()

    def execute(self, query, values):
        if query.startswith("SELECT billing_account_id FROM billing_account_tenants"):
            return Cursor()
        if query.startswith("SELECT plan_code, status"):
            return Cursor(None if self.policy is None else {
                "plan_code": self.policy["plan_code"], "status": self.policy["status"]
            })
        if query.startswith("INSERT INTO trial_grants"):
            if self.grant is not None:
                return Cursor()
            self.grant = {
                "grant_id": values[1], "package_preference": values[2],
                "started_at": values[3], "expires_at": values[4],
            }
            return Cursor(self.grant)
        if query.startswith("SELECT grant_id, package_preference"):
            return Cursor(self.grant)
        if query.startswith("INSERT INTO tenant_entitlements"):
            self.policy = {
                "tenant_id": values[0], "plan_code": "trial", "status": "trialing",
                "period_start": values[1], "period_end": values[2],
                "included_personalized": 5000, "included_events": 50000,
                "rate_limit_rpm": 20, "allow_overage": False,
                "spend_cap_usd_cents": None, "revision": 1,
            }
            return Cursor()
        if query.startswith("SELECT tenant_id, plan_code"):
            return Cursor(self.policy)
        if query.startswith("SELECT metric"):
            return Cursor(many=[])
        raise AssertionError(query)


def test_trial_activation_is_idempotent_and_keeps_first_expiry(monkeypatch):
    conn = TrialConnection()
    app.dependency_overrides.clear()
    from billing_service.app import get_connection
    app.dependency_overrides[get_connection] = lambda: conn
    monkeypatch.setenv("BILLING_INTERNAL_TOKEN", "t" * 40)
    monkeypatch.setenv("BILLING_SIGNING_SECRET", "s" * 40)
    try:
        with TestClient(app) as client:
            headers = {"X-Internal-Token": "t" * 40}
            assert client.post("/v1/internal/tenants/acme/trial", json={
                "package_preference": "starter"
            }).status_code == 401
            first = client.post("/v1/internal/tenants/acme/trial", headers=headers,
                                json={"package_preference": "starter"})
            assert first.status_code == 200, first.text
            first_payload = first.json()["payload"]
            assert first_payload["plan_code"] == "trial"
            assert first_payload["trial_package_preference"] == "starter"
            assert first_payload["trial_grant_id"]
            assert first_payload["trial_expires_at"]
            second = client.post("/v1/internal/tenants/acme/trial", headers=headers,
                                 json={"package_preference": "growth"})
            assert second.status_code == 200, second.text
            second_payload = second.json()["payload"]
            assert second_payload["trial_grant_id"] == first_payload["trial_grant_id"]
            assert second_payload["trial_expires_at"] == first_payload["trial_expires_at"]
            assert second_payload["trial_package_preference"] == "starter"
    finally:
        app.dependency_overrides.clear()
