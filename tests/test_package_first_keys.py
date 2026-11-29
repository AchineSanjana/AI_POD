"""A selected, verified Paddle plan is required before issuing account keys."""

import pytest
from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient

from src.accounts import service
from src.api.auth import require_package_for_account_key
from src.api.app import app
from src.monetization import access


def test_signup_in_package_first_mode_does_not_issue_keys(monkeypatch):
    monkeypatch.setenv("BILLING_PACKAGE_FIRST_KEYS", "true")
    monkeypatch.setattr(service, "get_account_by_email", lambda *a, **k: None)
    monkeypatch.setattr(service, "get_accounts_records", lambda *a, **k: {})
    monkeypatch.setattr(service, "hash_password", lambda password: "hashed")
    monkeypatch.setattr(service, "save_account_record", lambda *a, **k: None)
    monkeypatch.setattr(service, "issue_verification_for_account", lambda *a, **k: {"email_dispatched": False})
    monkeypatch.setattr(service, "issue_tenant_keys", lambda *a, **k: pytest.fail("keys issued at signup"))

    result = service.signup_company_account("Package First", "owner@example.com", "Password123!", config={"accounts": {}})
    assert result["private_key"] is None
    assert result["public_key"] is None


def test_first_keys_require_verified_paid_plan(monkeypatch):
    monkeypatch.setattr(service, "get_account_by_id", lambda *a, **k: {"tenant_id": "company_one"})
    monkeypatch.setattr(service, "get_tenant_public_key", lambda *a, **k: None)
    monkeypatch.setattr(service, "issue_tenant_keys", lambda *a, **k: {"sk": "sk_once", "pk": "pk_once"})
    monkeypatch.setattr("src.monetization.access.paid_plan_allowed", lambda *a, **k: False)
    with pytest.raises(service.AccountError):
        service.claim_account_keys("acc_one")

    monkeypatch.setattr("src.monetization.access.paid_plan_allowed", lambda *a, **k: True)
    assert service.claim_account_keys("acc_one")["private_key"] == "sk_once"
    monkeypatch.setattr(service, "get_tenant_public_key", lambda *a, **k: "pk_existing")
    with pytest.raises(service.AccountError):
        service.claim_account_keys("acc_one")


def test_existing_account_key_is_inactive_without_paddle_plan(monkeypatch):
    monkeypatch.setenv("BILLING_PACKAGE_FIRST_KEYS", "true")
    monkeypatch.setattr("src.accounts.storage.get_account_by_tenant_id", lambda *a, **k: ("acc_one", {}))
    monkeypatch.setattr("src.monetization.access.paid_plan_allowed", lambda *a, **k: False)
    with pytest.raises(Exception) as error:
        require_package_for_account_key("company_one")
    assert error.value.status_code == 403


def test_paddle_trial_and_scheduled_cancellation_keep_access_until_canceled(monkeypatch):
    today = datetime.now(timezone.utc).date()
    snapshot = {
        "plan_code": "starter", "status": "trialing",
        "period_start": (today - timedelta(days=1)).isoformat(),
        "period_end": (today + timedelta(days=6)).isoformat(),
        "scheduled_change_action": "cancel",
    }
    monkeypatch.setattr(access, "get_entitlement", lambda *a, **k: snapshot)
    assert access.paid_plan_allowed("company_one")
    snapshot["status"] = "canceled"
    assert not access.paid_plan_allowed("company_one")
    snapshot["status"] = "trialing"
    snapshot["plan_code"] = "trial"
    assert not access.paid_plan_allowed("company_one")


def test_unauthed_caller_cannot_issue_keys_for_arbitrary_tenant():
    with TestClient(app) as client:
        response = client.post("/v1/onboard/issue-keys", json={"tenant_id": "company_one"})
    assert response.status_code == 401
