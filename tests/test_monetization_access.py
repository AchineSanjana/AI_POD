"""Package expiry changes serving rights without changing tenant API keys."""

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from src.api.app import app
from src.monetization.access import personalization_allowed


def test_access_follows_tenant_entitlement_period(monkeypatch):
    monkeypatch.setenv("BILLING_ACCESS_ENFORCEMENT", "true")
    today = datetime.now(timezone.utc).date()
    snapshot = {
        "status": "trialing",
        "period_start": (today - timedelta(days=1)).isoformat(),
        "period_end": (today + timedelta(days=1)).isoformat(),
    }
    monkeypatch.setattr("src.monetization.access.get_entitlement", lambda tenant: snapshot if tenant == "acme" else None)
    assert personalization_allowed("acme")
    assert not personalization_allowed("another_company")
    snapshot["period_end"] = today.isoformat()
    assert not personalization_allowed("acme")
    snapshot["period_end"] = (today + timedelta(days=1)).isoformat()
    snapshot["status"] = "suspended"
    assert not personalization_allowed("acme")


def test_expired_package_returns_fallback_with_valid_key(monkeypatch):
    monkeypatch.setenv("BILLING_ACCESS_ENFORCEMENT", "true")
    monkeypatch.setenv("AI_POD_ENV", "development")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setattr("src.monetization.access.get_entitlement", lambda tenant: None)
    with TestClient(app) as client:
        response = client.get(
            "/v1/recommendations?customer_id=7590-VHVEG&top_n=3",
            headers={"X-API-Key": "pk-telco-xxxx"},
        )
    assert response.status_code == 200
    assert response.json()["tenant_id"] == "telco_default"
    assert response.json()["fallback"] is True
