"""Billing routes use the existing login session as the tenant authority."""

from fastapi.testclient import TestClient
from requests import HTTPError, Response

from src.accounts.session import get_current_account
from src.api.app import app


def test_billing_requires_login():
    with TestClient(app) as client:
        assert client.get("/v1/billing/catalog").status_code == 401
        assert client.post("/v1/billing/checkout", json={"plan_code": "starter", "interval": "month"}).status_code == 401
        assert client.post("/v1/billing/portal-session").status_code == 401
        assert client.post("/v1/billing/plan-change/preview", json={"plan_code": "growth"}).status_code == 401
        assert client.post("/v1/billing/plan-change", json={"plan_code": "growth"}).status_code == 401


def test_public_catalog_needs_no_login_and_excludes_private_fields(monkeypatch):
    monkeypatch.setattr("src.api.billing.get_paddle_catalog", lambda: {
        "environment": "sandbox", "client_token": "test_browser_token", "tiers": [],
        "api_key": "server-only", "internal_token": "server-only",
    })
    with TestClient(app) as client:
        result = client.get("/v1/billing/public-catalog", headers={"x-vercel-ip-country": "GB"})
    assert result.status_code == 200
    assert result.json() == {
        "environment": "sandbox", "client_token": "test_browser_token", "tiers": [], "country_code": "GB",
    }


def test_checkout_and_portal_use_authenticated_tenant(monkeypatch):
    seen = []
    app.dependency_overrides[get_current_account] = lambda: {
        "tenant_id": "signed_in_company", "email": "owner@example.com",
    }
    monkeypatch.setattr("src.api.billing.get_paddle_catalog", lambda: {
        "environment": "sandbox", "client_token": "test_token", "tiers": [],
    })
    monkeypatch.setattr("src.api.billing.get_entitlement", lambda tenant, refresh: {
        "status": "trialing", "plan_code": "starter", "included_personalized": 100_000,
    } if tenant == "signed_in_company" and refresh else None)

    def checkout(tenant, plan, interval):
        seen.append((tenant, plan, interval))
        return {"environment": "sandbox", "price_id": "pri_server_selected", "intent_id": "intent"}

    def portal(tenant, action):
        seen.append((tenant, "portal", action))
        return "https://customer-portal.paddle.com/example"

    monkeypatch.setattr("src.api.billing.create_paddle_checkout", checkout)
    monkeypatch.setattr("src.api.billing.create_paddle_portal_session", portal)
    monkeypatch.setattr("src.api.billing.request_paddle_plan_change", lambda tenant, plan, preview, interval: (
        seen.append((tenant, plan, preview, interval)) or {"kind": "interval_change", "plan_code": plan, "interval": interval}
    ))
    try:
        with TestClient(app) as client:
            catalog = client.get("/v1/billing/catalog", headers={"x-vercel-ip-country": "GB"})
            assert catalog.status_code == 200
            assert catalog.json()["country_code"] == "GB"
            assert "country_code" not in client.get("/v1/billing/catalog").json()
            result = client.post("/v1/billing/checkout", json={
                "plan_code": "starter", "interval": "year", "tenant_id": "attacker",
            })
            assert result.status_code == 200
            assert result.json()["price_id"] == "pri_server_selected"
            assert client.get("/v1/billing/status").json()["status"] == "trialing"
            assert client.post("/v1/billing/portal-session").json()["url"].startswith("https://")
            assert client.post("/v1/billing/portal-session?action=cancel").status_code == 200
            assert client.post("/v1/billing/plan-change/preview", json={
                "plan_code": "starter", "interval": "year", "tenant_id": "attacker",
            }).status_code == 200
            assert client.post("/v1/billing/plan-change", json={"plan_code": "starter", "interval": "year"}).status_code == 200
    finally:
        app.dependency_overrides.clear()
    assert seen == [("signed_in_company", "starter", "year"),
                    ("signed_in_company", "portal", "overview"),
                    ("signed_in_company", "portal", "cancel"),
                    ("signed_in_company", "starter", True, "year"),
                    ("signed_in_company", "starter", False, "year")]


def test_checkout_conflict_keeps_billing_service_message(monkeypatch):
    app.dependency_overrides[get_current_account] = lambda: {"tenant_id": "signed_in_company"}
    upstream = Response()
    upstream.status_code = 409
    upstream._content = b'{"detail":"A different plan checkout is open."}'

    def conflicting_checkout(*_):
        raise HTTPError(response=upstream)

    monkeypatch.setattr("src.api.billing.create_paddle_checkout", conflicting_checkout)
    try:
        with TestClient(app) as client:
            response = client.post("/v1/billing/checkout", json={"plan_code": "starter", "interval": "month"})
            assert response.status_code == 409
            assert response.json()["detail"] == "A different plan checkout is open."
    finally:
        app.dependency_overrides.clear()
