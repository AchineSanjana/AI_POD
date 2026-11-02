"""Paddle Sandbox checkout and verified entitlement activation."""

import hashlib
import hmac
import json
import time
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from billing_service.app import app, create_paddle_checkout, get_connection
from billing_service.app import SandboxCheckoutRequest
from billing_service.paddle import catalog_config, verify_signature


PRICE_ID = "pri_" + "a" * 26
YEAR_PRICE_ID = "pri_" + "b" * 26


class BillingConnection:
    def __init__(self):
        self.intent_id = str(uuid4())
        self.intent = {"tenant_id": "company_one", "plan_code": "starter", "price_id": PRICE_ID,
                       "status": "pending", "transaction_id": None, "last_event_at": None}
        self.event_ids = set()
        self.grants = 0
        self.subscription_id = None
        self.status = None

    def transaction(self):
        return nullcontext()

    def execute(self, sql, params):
        self.sql, self.params = sql, params
        if "INSERT INTO tenant_entitlements" in sql:
            self.grants += 1
        if "UPDATE paddle_checkout_intents SET status = 'paid'" in sql:
            self.intent["status"] = "paid"
            self.subscription_id = params[1]
            self.intent["last_event_at"] = params[2]
        if "UPDATE tenant_entitlements SET status = %s" in sql:
            self.status = params[0]
        return self

    def fetchone(self):
        if "INSERT INTO paddle_webhook_events" in self.sql:
            event_id = self.params[0]
            if event_id in self.event_ids:
                return None
            self.event_ids.add(event_id)
            return {"event_id": event_id}
        if "FROM paddle_checkout_intents" in self.sql:
            if "WHERE subscription_id" in self.sql:
                return {**self.intent, "intent_id": self.intent_id} if self.params[0] == self.subscription_id else None
            return self.intent if self.params[0] == self.intent_id else None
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
    yearly = create_paddle_checkout("company_one", SandboxCheckoutRequest(plan_code="starter", interval="year"), None, db)
    assert yearly["price_id"] == YEAR_PRICE_ID
    assert [tier["name"] for tier in catalog_config()["tiers"]] == ["Starter", "Pro", "Advanced"]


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

    def connection_override():
        yield db

    app.dependency_overrides[get_connection] = connection_override
    event = {
        "event_id": "evt_" + "a" * 26,
        "event_type": "transaction.completed",
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "data": {
            "id": "txn_" + "b" * 26, "status": "completed",
            "subscription_id": "sub_" + "c" * 26,
            "custom_data": {"intent_id": db.intent_id},
            "items": [{"price": {"id": PRICE_ID}, "quantity": 1}],
            "billing_period": {"starts_at": "2026-11-01T00:00:00Z", "ends_at": "2026-12-01T00:00:00Z"},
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
            assert first.json()["status"] == "activated"
            second = client.post("/v1/paddle/webhook", content=body,
                                 headers={"Paddle-Signature": _signed(body)})
            assert second.json()["status"] == "duplicate"
            assert db.grants == 1
            changed = {
                "event_id": "evt_" + "d" * 26, "event_type": "subscription.updated",
                "occurred_at": (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat(),
                "data": {"id": db.subscription_id, "status": "past_due"},
            }
            changed_body = json.dumps(changed).encode()
            updated = client.post("/v1/paddle/webhook", content=changed_body,
                                  headers={"Paddle-Signature": _signed(changed_body)})
            assert updated.json()["status"] == "past_due"
            assert db.status == "past_due"
    finally:
        app.dependency_overrides.clear()
