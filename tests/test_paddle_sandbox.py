"""Paddle Sandbox checkout and verified entitlement activation."""

import hashlib
import hmac
import importlib
import json
import time
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from billing_service.app import app, create_paddle_checkout
from billing_service.app import SandboxCheckoutRequest
from billing_service.fulfillment import paid_access_granted
from billing_service.paddle import catalog_config, verify_signature

billing_app = importlib.import_module("billing_service.app")


PRICE_ID = "pri_" + "a" * 26
YEAR_PRICE_ID = "pri_" + "b" * 26


class BillingConnection:
    def __init__(self):
        self.intent_id = str(uuid4())
        self.intent = {"tenant_id": "company_one", "plan_code": "starter", "price_id": PRICE_ID,
                       "status": "pending", "transaction_id": None, "subscription_id": None,
                       "last_event_at": None}
        self.event_ids = set()
        self.grants = 0
        self.subscription_id = None
        self.subscription = None
        self.status = None
        self.recent_pending = False

    def transaction(self):
        return nullcontext()

    def execute(self, sql, params):
        self.sql, self.params = sql, params
        if "INSERT INTO paddle_checkout_intents" in sql:
            self.intent_id = str(params[0])
            self.intent.update({"plan_code": params[2], "price_id": params[3]})
        if "SET transaction_id = %s" in sql and "status = 'pending'" in sql:
            self.intent["transaction_id"] = params[0]
        if "INSERT INTO tenant_entitlements" in sql:
            self.grants += 1
        if "UPDATE paddle_checkout_intents SET status = 'paid'" in sql:
            self.intent["status"] = "paid"
            self.subscription_id = params[1]
            self.intent["subscription_id"] = params[1]
            self.intent["last_event_at"] = params[2]
        if "UPDATE paddle_checkout_intents SET status = 'trialing'" in sql:
            self.intent["status"] = "trialing"
            self.subscription_id = params[0]
            self.intent["subscription_id"] = params[0]
        if "UPDATE tenant_entitlements SET status = %s" in sql:
            self.status = params[0]
        if "INSERT INTO paddle_subscriptions AS s" in sql:
            self.subscription = {"tenant_id": params[2], "status": params[3], "price_id": params[4],
                                 "period_start": params[8], "period_end": params[9]}
        if "INSERT INTO tenant_entitlements" in sql:
            self.status = params[2]
            self.entitlement_plan = params[1]
        return self

    def fetchone(self):
        if "status = 'pending'" in self.sql and "INTERVAL '30 minutes'" in self.sql:
            return {"intent_id": self.intent_id, "price_id": self.intent["price_id"],
                    "transaction_id": self.intent["transaction_id"]} if self.recent_pending else None
        if "INSERT INTO paddle_webhook_events" in self.sql:
            event_id = self.params[0]
            if event_id in self.event_ids:
                return None
            self.event_ids.add(event_id)
            return {"event_id": event_id}
        if "FROM paddle_checkout_intents" in self.sql:
            if "JOIN paddle_subscriptions AS s" in self.sql:
                if self.subscription and self.intent["status"] in {"paid", "trialing"}:
                    return {**self.subscription, "tenant_id": self.intent["tenant_id"],
                            "plan_code": self.intent["plan_code"],
                            "checkout_price_id": self.intent["price_id"],
                            "current_price_id": self.subscription["price_id"]}
                return None
            if "WHERE subscription_id" in self.sql:
                return {**self.intent, "intent_id": self.intent_id} if self.params[0] == self.subscription_id else None
            return self.intent if self.params[0] == self.intent_id else None
        if "FROM paddle_subscriptions WHERE subscription_id" in self.sql:
            return self.subscription
        if "INSERT INTO paddle_subscriptions AS s" in self.sql:
            return {"tenant_id": "company_one"}
        return None


def _signed(body, secret="pdl_ntfset_test"):
    timestamp = int(time.time())
    signature = hmac.new(secret.encode(), str(timestamp).encode() + b":" + body, hashlib.sha256).hexdigest()
    return f"ts={timestamp};h1={signature}"


def test_paddle_signature_requires_raw_body_and_recent_timestamp():
    body = b'{"event_id":"evt_one"}'
    header = _signed(body)
    assert verify_signature(body, header, "pdl_ntfset_test")
    assert not verify_signature(body + b" ", header, "pdl_ntfset_test")
    assert not verify_signature(body, header, "wrong")
    stale = f"ts={int(time.time()) - 120};h1={'0' * 64}"
    assert not verify_signature(body, stale, "pdl_ntfset_test")


def test_checkout_uses_server_selected_price(monkeypatch):
    monkeypatch.setattr(billing_app, "create_checkout_transaction", lambda *_: "txn_" + "z" * 26)
    monkeypatch.setenv("PADDLE_ENV", "sandbox")
    monkeypatch.setenv("PADDLE_SANDBOX_CLIENT_TOKEN", "test_client_token")
    for code, monthly, yearly in (("STARTER", "a", "b"), ("GROWTH", "c", "d"), ("SCALE", "e", "f")):
        monkeypatch.setenv(f"PADDLE_SANDBOX_{code}_MONTH_PRICE_ID", "pri_" + monthly * 26)
        monkeypatch.setenv(f"PADDLE_SANDBOX_{code}_YEAR_PRICE_ID", "pri_" + yearly * 26)
    db = BillingConnection()
    result = create_paddle_checkout("company_one", SandboxCheckoutRequest(plan_code="starter"), None, db)
    assert result["price_id"] == PRICE_ID
    assert result["client_token"].startswith("test_")
    assert result["environment"] == "sandbox"
    assert result["intent_id"]
    assert result["transaction_id"] == "txn_" + "z" * 26
    yearly = create_paddle_checkout("company_one", SandboxCheckoutRequest(plan_code="starter", interval="year"), None, BillingConnection())
    assert yearly["price_id"] == YEAR_PRICE_ID
    assert [tier["name"] for tier in catalog_config()["tiers"]] == ["Starter", "Pro", "Advanced"]


def test_checkout_blocks_another_purchase_while_confirmation_is_pending(monkeypatch):
    monkeypatch.setattr(billing_app, "create_checkout_transaction", lambda *_: "txn_" + "z" * 26)
    monkeypatch.setenv("PADDLE_ENV", "sandbox")
    monkeypatch.setenv("PADDLE_SANDBOX_CLIENT_TOKEN", "test_client_token")
    for code, monthly, yearly in (("STARTER", "a", "b"), ("GROWTH", "c", "d"), ("SCALE", "e", "f")):
        monkeypatch.setenv(f"PADDLE_SANDBOX_{code}_MONTH_PRICE_ID", "pri_" + monthly * 26)
        monkeypatch.setenv(f"PADDLE_SANDBOX_{code}_YEAR_PRICE_ID", "pri_" + yearly * 26)
    db = BillingConnection()
    db.recent_pending = True
    with pytest.raises(HTTPException) as error:
        create_paddle_checkout("company_one", SandboxCheckoutRequest(plan_code="growth"), None, db)
    assert error.value.status_code == 409
    assert "different plan checkout" in error.value.detail


def test_checkout_reopens_same_draft_transaction(monkeypatch):
    monkeypatch.setenv("PADDLE_ENV", "sandbox")
    monkeypatch.setenv("PADDLE_SANDBOX_CLIENT_TOKEN", "test_client_token")
    for code, monthly, yearly in (("STARTER", "a", "b"), ("GROWTH", "c", "d"), ("SCALE", "e", "f")):
        monkeypatch.setenv(f"PADDLE_SANDBOX_{code}_MONTH_PRICE_ID", "pri_" + monthly * 26)
        monkeypatch.setenv(f"PADDLE_SANDBOX_{code}_YEAR_PRICE_ID", "pri_" + yearly * 26)
    db = BillingConnection()
    db.recent_pending = True
    db.intent["transaction_id"] = "txn_" + "z" * 26
    monkeypatch.setattr(billing_app, "checkout_transaction_status", lambda *_: "draft")
    monkeypatch.setattr(billing_app, "create_checkout_transaction", lambda *_: pytest.fail("created duplicate transaction"))
    first = create_paddle_checkout("company_one", SandboxCheckoutRequest(plan_code="starter"), None, db)
    second = create_paddle_checkout("company_one", SandboxCheckoutRequest(plan_code="starter"), None, db)
    assert first["intent_id"] == second["intent_id"] == db.intent_id
    assert first["transaction_id"] == second["transaction_id"] == db.intent["transaction_id"]


def test_checkout_rejects_existing_paddle_trial(monkeypatch):
    monkeypatch.setattr(billing_app, "create_checkout_transaction", lambda *_: "txn_" + "z" * 26)
    monkeypatch.setenv("PADDLE_ENV", "sandbox")
    monkeypatch.setenv("PADDLE_SANDBOX_CLIENT_TOKEN", "test_client_token")
    for code, monthly, yearly in (("STARTER", "a", "b"), ("GROWTH", "c", "d"), ("SCALE", "e", "f")):
        monkeypatch.setenv(f"PADDLE_SANDBOX_{code}_MONTH_PRICE_ID", "pri_" + monthly * 26)
        monkeypatch.setenv(f"PADDLE_SANDBOX_{code}_YEAR_PRICE_ID", "pri_" + yearly * 26)

    class ExistingTrial(BillingConnection):
        def fetchone(self):
            if "SELECT plan_code, status FROM tenant_entitlements" in self.sql:
                return {"plan_code": "starter", "status": "trialing"}
            return super().fetchone()

    with pytest.raises(HTTPException) as error:
        create_paddle_checkout("company_one", SandboxCheckoutRequest(plan_code="growth"), None, ExistingTrial())
    assert error.value.status_code == 409


def test_catalog_requires_explicit_sandbox_environment(monkeypatch):
    monkeypatch.delenv("PADDLE_ENV", raising=False)
    try:
        catalog_config()
    except ValueError as exc:
        assert "PADDLE_ENV=sandbox" in str(exc)
    else:
        raise AssertionError("Catalog must reject a missing Paddle environment")


def test_verified_completed_transaction_activates_once(monkeypatch):
    monkeypatch.setenv("PADDLE_SANDBOX_WEBHOOK_SECRET", "pdl_ntfset_test")
    db = BillingConnection()
    monkeypatch.setattr(billing_app, "webhook_connection", lambda: nullcontext(db))
    event = {
        "event_id": "evt_" + "a" * 26,
        "event_type": "transaction.completed",
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "data": {
            "id": "txn_" + "b" * 26, "status": "completed", "customer_id": "ctm_" + "e" * 26,
            "subscription_id": "sub_" + "c" * 26,
            "custom_data": {"intent_id": db.intent_id},
            "items": [{"price": {"id": PRICE_ID}, "quantity": 1}],
        },
    }
    body = json.dumps(event).encode()
    try:
        with TestClient(app) as client:
            invalid = client.post("/v1/paddle/webhook", content=body, headers={"Paddle-Signature": "invalid"})
            assert invalid.status_code == 401
            assert db.grants == 0
            wrong = json.loads(body)
            wrong["event_id"] = "evt_" + "z" * 26
            wrong["data"]["items"][0]["price"]["id"] = "pri_" + "z" * 26
            wrong_body = json.dumps(wrong).encode()
            rejected = client.post("/v1/paddle/webhook", content=wrong_body,
                                   headers={"Paddle-Signature": _signed(wrong_body)})
            assert rejected.status_code == 409
            assert db.grants == 0
            first = client.post("/v1/paddle/webhook", content=body,
                                headers={"Paddle-Signature": _signed(body)})
            assert first.status_code == 200, first.text
            assert first.json()["status"] == "awaiting_subscription"
            second = client.post("/v1/paddle/webhook", content=body,
                                 headers={"Paddle-Signature": _signed(body)})
            assert second.json()["status"] == "duplicate"
            assert db.grants == 0
            changed = {
                "event_id": "evt_" + "d" * 26, "event_type": "subscription.created",
                "occurred_at": (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat(),
                "data": {"id": db.subscription_id, "customer_id": "ctm_" + "e" * 26,
                         "status": "active", "items": [{"price": {"id": PRICE_ID,
                         "product_id": "pro_" + "f" * 26}}],
                         "current_billing_period": {"starts_at": "2026-11-01T00:00:00Z",
                                                    "ends_at": "2026-12-01T00:00:00Z"}},
            }
            changed_body = json.dumps(changed).encode()
            updated = client.post("/v1/paddle/webhook", content=changed_body,
                                  headers={"Paddle-Signature": _signed(changed_body)})
            assert updated.json()["status"] == "subscription_synced"
            assert db.grants == 1
            assert db.status == "active"
    finally:
        app.dependency_overrides.clear()


def test_scheduled_cancel_keeps_access_until_status_changes():
    assert paid_access_granted("active", "cancel")
    assert paid_access_granted("trialing", "pause")
    assert not paid_access_granted("canceled", None)
    assert not paid_access_granted("paused", None)
    assert not paid_access_granted("past_due", None)


def test_verified_trialing_subscription_grants_access_without_charge(monkeypatch):
    monkeypatch.setenv("PADDLE_SANDBOX_WEBHOOK_SECRET", "pdl_ntfset_test")
    db = BillingConnection()
    monkeypatch.setattr(billing_app, "webhook_connection", lambda: nullcontext(db))
    event = {
        "event_id": "evt_" + "t" * 26,
        "event_type": "subscription.created",
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "data": {
            "id": "sub_" + "s" * 26, "customer_id": "ctm_" + "c" * 26,
            "status": "trialing", "custom_data": {"intent_id": db.intent_id},
            "started_at": "2026-11-02T00:00:00Z",
            "next_billed_at": "2026-11-09T00:00:00Z",
            "items": [{"price": {"id": PRICE_ID, "product_id": "pro_" + "p" * 26}}],
        },
    }
    body = json.dumps(event).encode()
    with TestClient(app) as client:
        response = client.post("/v1/paddle/webhook", content=body,
                               headers={"Paddle-Signature": _signed(body)})
    assert response.status_code == 200, response.text
    assert db.intent["status"] == "trialing"
    assert db.status == "trialing"
    assert db.grants == 1


def test_portal_session_uses_authenticated_tenant_lookup(monkeypatch):
    class PortalConnection:
        def execute(self, sql, params):
            assert params == ("company_one",)
            return self

        def fetchall(self):
            return [{"customer_id": "ctm_server", "subscription_id": "sub_server"}]

    calls = []
    monkeypatch.setenv("BILLING_INTERNAL_TOKEN", "x" * 32)
    monkeypatch.setattr(billing_app, "create_portal_session_url",
                        lambda customer_id, subscription_ids, action: calls.append((customer_id, subscription_ids, action))
                        or "https://customer-portal.paddle.com/example")
    app.dependency_overrides[billing_app.get_connection] = lambda: PortalConnection()
    try:
        with TestClient(app) as client:
            unauthenticated = client.post("/v1/internal/tenants/company_one/paddle/portal-session",
                                          json={"customer_id": "ctm_attacker"})
            assert unauthenticated.status_code == 401
            authorized = client.post("/v1/internal/tenants/company_one/paddle/portal-session",
                                     headers={"X-Internal-Token": "x" * 32},
                                     json={"customer_id": "ctm_attacker"})
            assert authorized.status_code == 200
            assert authorized.json()["url"].startswith("https://")
            assert calls == [("ctm_server", ["sub_server"], "overview")]
    finally:
        app.dependency_overrides.clear()


def test_verified_plan_upgrade_changes_entitlement_limits(monkeypatch):
    monkeypatch.setenv("PADDLE_SANDBOX_WEBHOOK_SECRET", "pdl_ntfset_test")
    upgraded_price = "pri_" + "u" * 26
    monkeypatch.setenv("PADDLE_SANDBOX_GROWTH_MONTH_PRICE_ID", upgraded_price)
    db = BillingConnection()
    db.intent["status"] = "paid"
    db.subscription_id = "sub_" + "s" * 26
    db.intent["subscription_id"] = db.subscription_id
    db.subscription = {"tenant_id": "company_one", "status": "active", "price_id": PRICE_ID,
                       "period_start": datetime(2026, 11, 1, tzinfo=timezone.utc),
                       "period_end": datetime(2026, 12, 1, tzinfo=timezone.utc)}
    monkeypatch.setattr(billing_app, "webhook_connection", lambda: nullcontext(db))
    event = {
        "event_id": "evt_" + "u" * 26, "event_type": "subscription.updated",
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "data": {"id": db.subscription_id, "customer_id": "ctm_" + "c" * 26,
                 "status": "trialing", "custom_data": {"intent_id": db.intent_id},
                 "items": [{"price": {"id": upgraded_price,
                 "product_id": "pro_" + "p" * 26}}],
                 "current_billing_period": {"starts_at": "2026-11-01T00:00:00Z",
                                            "ends_at": "2026-12-01T00:00:00Z"}},
    }
    body = json.dumps(event).encode()
    with TestClient(app) as client:
        response = client.post("/v1/paddle/webhook", content=body,
                               headers={"Paddle-Signature": _signed(body)})
    assert response.status_code == 200, response.text
    assert db.subscription["price_id"] == upgraded_price
    assert db.entitlement_plan == "growth"
