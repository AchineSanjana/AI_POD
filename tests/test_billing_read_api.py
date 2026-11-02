"""Read-only tenant entitlement contract and owner visibility tests."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from billing_service import app as billing
from src.accounts.session import get_current_account
from src.accounts import session as account_session
from src.api.app import app as engine_app
from src.api import accounts as account_api
from src.api import auth as engine_auth
from src.monetization import entitlements


class FakeConnection:
    def execute(self, sql, args):
        if sql.startswith("SELECT billing_account_id FROM billing_account_tenants"):
            return SimpleNamespace(fetchone=lambda: None)
        if "FROM tenant_entitlements" in sql:
            if args[0] != "tenant_a":
                return SimpleNamespace(fetchone=lambda: None)
            row = {
                "tenant_id": "tenant_a", "plan_code": "pilot", "status": "trialing",
                "period_start": date(2026, 11, 1), "period_end": date(2026, 12, 1),
                "included_personalized": 10000, "included_events": 100000,
                "rate_limit_rpm": 20, "allow_overage": False,
                "spend_cap_usd_cents": 0, "revision": 1,
            }
            return SimpleNamespace(fetchone=lambda: row)
        assert args == ("tenant_a", "tenant_a", date(2026, 11, 1), date(2026, 12, 1))
        return SimpleNamespace(fetchall=lambda: [
            {"metric": "recommendation_personalized", "total": 42},
            {"metric": "recommendation_fallback", "total": 3},
        ])


def test_billing_api_requires_internal_token_and_signs_tenant_snapshot(monkeypatch):
    monkeypatch.setenv("BILLING_INTERNAL_TOKEN", "t" * 32)
    monkeypatch.setenv("BILLING_SIGNING_SECRET", "x" * 32)
    billing.app.dependency_overrides[billing.get_connection] = lambda: FakeConnection()
    try:
        with TestClient(billing.app) as client:
            assert client.get("/health").status_code == 200
            assert client.get("/v1/internal/tenants/tenant_a/entitlements").status_code == 401
            headers = {"X-Internal-Token": "t" * 32}
            response = client.get("/v1/internal/tenants/tenant_a/entitlements", headers=headers)
            assert response.status_code == 200
            document = response.json()
            assert document["payload"]["tenant_id"] == "tenant_a"
            assert document["payload"]["usage"]["recommendation_personalized"] == 42
            assert document["payload"]["usage"]["recommendation_empty"] == 0
            assert document["signature"] == billing.sign_payload(document["payload"], "x" * 32)
            assert client.get("/v1/internal/tenants/tenant_b/entitlements", headers=headers).status_code == 404
    finally:
        billing.app.dependency_overrides.clear()


def test_child_business_uses_owner_package_and_pooled_usage():
    class LinkedConnection:
        def execute(self, sql, args):
            if sql.startswith("SELECT billing_account_id FROM billing_account_tenants"):
                return SimpleNamespace(fetchone=lambda: {"billing_account_id": "owner"})
            if "FROM tenant_entitlements" in sql:
                assert args == ("owner",)
                return SimpleNamespace(fetchone=lambda: {
                    "tenant_id": "owner", "plan_code": "growth", "status": "active",
                    "period_start": date(2026, 11, 1), "period_end": date(2026, 12, 1),
                    "included_personalized": 100, "included_events": 1000,
                    "rate_limit_rpm": 20, "allow_overage": False,
                    "spend_cap_usd_cents": None, "revision": 1,
                })
            assert args == ("owner", "owner", date(2026, 11, 1), date(2026, 12, 1))
            return SimpleNamespace(fetchall=lambda: [{"metric": "recommendation_personalized", "total": 70}])

    snapshot = billing.get_tenant_snapshot(LinkedConnection(), "fashion")
    assert snapshot["tenant_id"] == "fashion"
    assert snapshot["billing_account_id"] == "owner"
    assert snapshot["usage"]["recommendation_personalized"] == 70


def test_engine_rejects_wrong_tenant_and_bad_signature(monkeypatch):
    monkeypatch.setenv("BILLING_API_URL", "https://billing.example")
    monkeypatch.setenv("BILLING_INTERNAL_TOKEN", "t" * 32)
    monkeypatch.setenv("BILLING_SIGNING_SECRET", "s" * 32)
    entitlements.clear_entitlement_cache()
    future = (datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat()
    payload = {"schema_version": 1, "tenant_id": "tenant_b", "status": "active", "expires_at": future}
    document = {"payload": payload, "signature": billing.sign_payload(payload, "s" * 32)}
    response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: document)
    monkeypatch.setattr(entitlements.requests, "get", lambda *a, **k: response)
    assert entitlements.get_entitlement("tenant_a") is None
    payload["tenant_id"] = "tenant_a"
    assert entitlements.get_entitlement("tenant_a") is None  # signature no longer matches


def test_owner_usage_endpoint_is_scoped_to_session_tenant(monkeypatch):
    seen = []
    engine_app.dependency_overrides[get_current_account] = lambda: {"tenant_id": "tenant_a"}
    monkeypatch.setattr(account_api, "get_entitlement", lambda tenant: seen.append(tenant) or {
        "tenant_id": tenant, "usage": {"recommendation_personalized": 42}
    })
    try:
        with TestClient(engine_app) as client:
            response = client.get("/v1/accounts/billing/usage")
            assert response.status_code == 200
            assert response.json()["tenant_id"] == "tenant_a"
    finally:
        engine_app.dependency_overrides.clear()
    assert seen == ["tenant_a"]


def test_predictable_demo_keys_cannot_open_production_billing_or_engine(monkeypatch):
    monkeypatch.setenv("AI_POD_ENV", "production")
    assert engine_auth.get_key_record("sk-telco-xxxx") is None
    assert engine_auth.get_key_record("pk-telco-xxxx") is None
    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.delenv("AI_POD_ENV")
    assert engine_auth.get_key_record("sk-telco-xxxx") is None


def test_production_session_requires_unique_secret(monkeypatch):
    monkeypatch.setenv("AI_POD_ENV", "production")
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    try:
        account_session._jwt_secret()
    except RuntimeError as exc:
        assert "JWT_SECRET_KEY" in str(exc)
    else:
        raise AssertionError("Production accepted default session secret")
    monkeypatch.setenv("JWT_SECRET_KEY", "a" * 32)
    assert account_session._jwt_secret() == "a" * 32
