"""Read-only tenant entitlement contract and owner visibility tests."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from billing_service import app as billing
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
        if "FROM paddle_checkout_intents AS i" in sql:
            return SimpleNamespace(fetchone=lambda: None)
        if "FROM paddle_plan_changes" in sql:
            return SimpleNamespace(fetchone=lambda: None)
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
            if "FROM paddle_checkout_intents AS i" in sql:
                return SimpleNamespace(fetchone=lambda: None)
            if "FROM paddle_plan_changes" in sql:
                return SimpleNamespace(fetchone=lambda: None)
            assert args == ("owner", "owner", date(2026, 11, 1), date(2026, 12, 1))
            return SimpleNamespace(fetchall=lambda: [{"metric": "recommendation_personalized", "total": 70}])

    snapshot = billing.get_tenant_snapshot(LinkedConnection(), "fashion")
    assert snapshot["tenant_id"] == "fashion"
    assert snapshot["billing_account_id"] == "owner"
    assert snapshot["usage"]["recommendation_personalized"] == 70


def test_pending_downgrade_keeps_access_then_reports_lower_tier(monkeypatch):
    class PendingConnection(FakeConnection):
        def execute(self, sql, args):
            if "FROM tenant_entitlements" in sql:
                return SimpleNamespace(fetchone=lambda: {
                    "tenant_id": "tenant_a", "plan_code": "scale", "status": "active",
                    "period_start": date(2026, 11, 1), "period_end": date(2026, 12, 1),
                    "included_personalized": 5_000_000, "included_events": 50_000_000,
                    "rate_limit_rpm": 3_000, "allow_overage": False,
                    "spend_cap_usd_cents": None, "revision": 1,
                })
            if "FROM paddle_checkout_intents AS i" in sql:
                return SimpleNamespace(fetchone=lambda: {
                    "scheduled_change_action": None, "scheduled_change_at": None,
                    "price_id": "pri_starter",
                })
            if "FROM paddle_plan_changes" in sql:
                return SimpleNamespace(fetchone=lambda: {
                    "from_plan_code": "scale", "to_plan_code": "starter",
                    "effective_at": datetime(2026, 11, 20, tzinfo=timezone.utc),
                    "state": "pending",
                })
            return super().execute(sql, args)

    monkeypatch.setattr(billing, "price_details", lambda price: ("starter", "month"))
    before = billing.get_tenant_snapshot(
        PendingConnection(), "tenant_a", datetime(2026, 11, 15, tzinfo=timezone.utc),
    )
    assert before["plan_code"] == "scale"
    assert before["pending_plan_code"] == "starter"
    after = billing.get_tenant_snapshot(
        PendingConnection(), "tenant_a", datetime(2026, 11, 21, tzinfo=timezone.utc),
    )
    assert after["plan_code"] == "starter"
    assert after["included_personalized"] == 100_000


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


