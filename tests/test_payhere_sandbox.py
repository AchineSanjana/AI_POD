"""PayHere sandbox protocol and the paid-entitlement webhook boundary."""

from contextlib import nullcontext
from decimal import Decimal
import hashlib

from fastapi.testclient import TestClient
from fastapi import HTTPException

from billing_service.app import app, get_connection, create_sandbox_checkout, SandboxCheckoutRequest
from billing_service.payhere import checkout_hash, notification_hash
from src.api import accounts as engine_accounts


class PaymentConnection:
    def __init__(self):
        self.order = {
            "tenant_id": "company_one", "plan_code": "starter",
            "amount": Decimal("100.00"), "currency": "LKR", "status": "pending",
            "subscription_id": None,
        }
        self.events = set()
        self.activated = 0
        self.suspended = 0

    def transaction(self):
        return nullcontext()

    def execute(self, sql, params):
        self.sql = sql
        self.params = params
        if "INSERT INTO tenant_entitlements" in sql:
            self.activated += 1
        if "UPDATE payhere_checkout_orders SET status = 'paid'" in sql:
            self.order["status"] = "paid"
        if "UPDATE tenant_entitlements SET status = 'suspended'" in sql:
            self.suspended += 1
        return self

    def fetchone(self):
        if "FROM payhere_checkout_orders" in self.sql:
            return self.order if self.params[0] == "ph_test" else None
        if "INSERT INTO payhere_notifications" in self.sql:
            key = self.params[0]
            if key in self.events:
                return None
            self.events.add(key)
            return {"event_key": key}
        return None


def test_payhere_hash_and_verified_notification_activate_once(monkeypatch):
    monkeypatch.setenv("PAYHERE_SANDBOX_MERCHANT_ID", "1212345")
    monkeypatch.setenv("PAYHERE_SANDBOX_MERCHANT_SECRET", "sandbox-secret")
    monkeypatch.setenv("PAYHERE_NOTIFY_URL", "https://example.test/v1/payhere/notify")
    monkeypatch.setenv("PAYHERE_RETURN_URL", "https://example.test/portal")
    monkeypatch.setenv("PAYHERE_CANCEL_URL", "https://example.test/portal")
    secret_hash = hashlib.md5(b"sandbox-secret").hexdigest().upper()
    expected = hashlib.md5(f"1212345ph_test100.00LKR{secret_hash}".encode()).hexdigest().upper()
    assert checkout_hash("1212345", "ph_test", "100.00", "LKR", "sandbox-secret") == expected
    db = PaymentConnection()

    def connection_override():
        yield db

    app.dependency_overrides[get_connection] = connection_override
    fields = {
        "merchant_id": "1212345", "order_id": "ph_test", "payment_id": "payment_1",
        "subscription_id": "sub_1", "payhere_amount": "100.00",
        "payhere_currency": "LKR", "status_code": "2",
        "message_type": "AUTHORIZATION_SUCCESS",
    }
    fields["md5sig"] = notification_hash(fields, "sandbox-secret")
    try:
        with TestClient(app) as client:
            invalid = client.post("/v1/payhere/notify", data={**fields, "md5sig": "0" * 32})
            assert invalid.status_code == 401
            assert db.activated == 0
            mismatch = client.post("/v1/payhere/notify", data={**fields, "payhere_amount": "200.00",
                                                               "md5sig": notification_hash({**fields, "payhere_amount": "200.00"}, "sandbox-secret")})
            assert mismatch.status_code == 409
            assert db.activated == 0
            first = client.post("/v1/payhere/notify", data=fields)
            assert first.status_code == 200, first.text
            assert first.json()["status"] == "activated"
            second = client.post("/v1/payhere/notify", data=fields)
            assert second.json()["status"] == "duplicate"
            assert db.activated == 1
            chargeback = {**fields, "status_code": "-3", "message_type": "RECURRING_STOPPED"}
            chargeback["md5sig"] = notification_hash(chargeback, "sandbox-secret")
            revoked = client.post("/v1/payhere/notify", data=chargeback)
            assert revoked.json()["status"] == "suspended"
            assert db.suspended == 1
    finally:
        app.dependency_overrides.clear()


def test_engine_never_issues_keys_without_verified_paid_entitlement(monkeypatch):
    monkeypatch.setattr(engine_accounts, "get_entitlement", lambda *args, **kwargs: None)
    monkeypatch.setattr(engine_accounts, "issue_tenant_keys", lambda *_: (_ for _ in ()).throw(AssertionError("issued")))
    try:
        engine_accounts.activate_paid_package({"tenant_id": "company_one"})
    except HTTPException as exc:
        assert exc.status_code == 409
    else:
        raise AssertionError("Unverified payment activated the package")


def test_checkout_requires_package_gating(monkeypatch):
    monkeypatch.setattr(engine_accounts, "package_key_gating_enabled", lambda: False)
    payload = engine_accounts.PayHereCheckoutRequest(
        plan_code="starter", first_name="Ada", last_name="Lee",
        phone="0771234567", address="1 Main St", city="Colombo",
    )
    try:
        engine_accounts.payhere_checkout(payload, {"tenant_id": "company_one", "email": "ada@example.test"})
    except HTTPException as exc:
        assert exc.status_code == 503
    else:
        raise AssertionError("Checkout started without package gating")


def test_billing_service_sets_sandbox_price_and_hides_secret(monkeypatch):
    monkeypatch.setenv("PAYHERE_SANDBOX_MERCHANT_ID", "1212345")
    monkeypatch.setenv("PAYHERE_SANDBOX_MERCHANT_SECRET", "sandbox-secret")
    monkeypatch.setenv("PAYHERE_NOTIFY_URL", "https://example.test/v1/payhere/notify")
    monkeypatch.setenv("PAYHERE_RETURN_URL", "https://example.test/portal")
    monkeypatch.setenv("PAYHERE_CANCEL_URL", "https://example.test/portal")
    monkeypatch.delenv("PAYHERE_SANDBOX_STARTER_LKR", raising=False)
    details = SandboxCheckoutRequest(
        plan_code="starter", email="ada@example.test", first_name="Ada",
        last_name="Lee", phone="0771234567", address="1 Main St", city="Colombo",
    )
    checkout = create_sandbox_checkout("company_one", details, None, PaymentConnection())
    assert checkout["checkout_url"] == "https://sandbox.payhere.lk/pay/checkout"
    assert checkout["fields"]["amount"] == "100.00"
    assert checkout["fields"]["hash"] == checkout_hash(
        "1212345", checkout["order_id"], "100.00", "LKR", "sandbox-secret"
    )
    assert "sandbox-secret" not in str(checkout)


def test_engine_issues_keys_after_verified_paid_entitlement(monkeypatch):
    monkeypatch.setattr(engine_accounts, "get_entitlement", lambda *args, **kwargs: {
        "tenant_id": "company_one", "status": "active", "plan_code": "starter",
    })
    monkeypatch.setattr(engine_accounts, "get_tenant_public_key", lambda *_: None)
    monkeypatch.setattr(engine_accounts, "issue_tenant_keys", lambda *_: {"sk": "sk-new", "pk": "pk-new"})
    result = engine_accounts.activate_paid_package({"tenant_id": "company_one"})
    assert result == {"status": "active", "plan_code": "starter", "keys_issued": True,
                      "private_key": "sk-new", "public_key": "pk-new"}
