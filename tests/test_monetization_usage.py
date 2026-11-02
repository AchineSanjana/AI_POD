"""Billing telemetry contract and duplicate-safe shadow metering tests."""

from __future__ import annotations

import json
import sys
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from billing_service.worker import parse_usage_event, poll_once, process_usage_event
from src.api.app import app
from src.api.auth import get_current_tenant, get_public_key_tenant
from src.api import recommendations, tracking
from src.monetization import usage


def test_emitter_sends_minimal_tenant_usage_only(monkeypatch):
    sent = []
    client = SimpleNamespace(send_message=lambda **kwargs: sent.append(kwargs))
    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(client=lambda *a, **k: client))
    monkeypatch.setenv("BILLING_USAGE_QUEUE_URL", "https://sqs.example/usage")

    assert usage.emit_usage_event("tenant_a", usage.PERSONALIZED_RECOMMENDATION)
    event = json.loads(sent[0]["MessageBody"])
    assert set(event) == {"schema_version", "event_id", "tenant_id", "metric", "count", "occurred_at"}
    assert event["tenant_id"] == "tenant_a"
    assert event["metric"] == "recommendation_personalized"
    assert event["count"] == 1
    assert sent[0]["QueueUrl"] == "https://sqs.example/usage"
    assert "customer_id" not in sent[0]["MessageBody"]
    assert "api_key" not in sent[0]["MessageBody"]


def test_emitter_failure_does_not_raise(monkeypatch):
    def fail(**kwargs):
        raise OSError("queue unavailable")

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(client=lambda *a, **k: SimpleNamespace(send_message=fail)))
    monkeypatch.setenv("BILLING_USAGE_QUEUE_URL", "https://sqs.example/usage")
    assert usage.emit_usage_event("tenant_a", usage.TRACKED_EVENT) is False


def test_successful_api_actions_are_counted_once(monkeypatch):
    recorded = []
    monkeypatch.setenv("BILLING_USAGE_QUEUE_URL", "https://sqs.example/usage")
    item = {"rank": 1, "product_id": "p1", "product_name": None, "category": None}
    monkeypatch.setattr(recommendations, "_recommend_for_customer", lambda *a, **k: ([item], False))
    monkeypatch.setattr(recommendations, "emit_usage_event", lambda *a: recorded.append(a))
    monkeypatch.setattr(tracking, "push_event", lambda event: None)
    monkeypatch.setattr(tracking, "push_tracking_event_to_sqs", lambda event: True)
    monkeypatch.setattr(tracking, "emit_usage_event", lambda *a: recorded.append(a))
    app.dependency_overrides[get_current_tenant] = lambda: "tenant_a"
    app.dependency_overrides[get_public_key_tenant] = lambda: "tenant_a"
    try:
        with TestClient(app) as client:
            assert client.get("/v1/recommendations", params={"customer_id": "c1"}).status_code == 200
            assert client.post("/v1/recommendations", json={"customer_id": "c1"}).status_code == 200
            assert client.get("/v1/recommendations/c1").status_code == 200
            assert client.get("/v1/recommendations").status_code == 422
            assert client.post("/v1/track", json={
                "event_type": "view", "session_id": "s1", "product_id": "p1",
            }).status_code == 202
            assert client.post("/v1/track", json={"bad": "payload"}).status_code == 400
            assert client.get("/health").status_code == 200
    finally:
        app.dependency_overrides.clear()
    assert recorded == [
        ("tenant_a", usage.PERSONALIZED_RECOMMENDATION),
        ("tenant_a", usage.PERSONALIZED_RECOMMENDATION),
        ("tenant_a", usage.PERSONALIZED_RECOMMENDATION),
        ("tenant_a", usage.TRACKED_EVENT),
    ]


def test_fallback_and_empty_recommendations_are_separate_metrics():
    item = {"rank": 1, "product_id": "popular"}
    assert usage.recommendation_metric([item], False) == usage.PERSONALIZED_RECOMMENDATION
    assert usage.recommendation_metric([item], True) == usage.FALLBACK_RECOMMENDATION
    assert usage.recommendation_metric([], False) == usage.EMPTY_RECOMMENDATION
    assert usage.recommendation_metric([], True) == usage.EMPTY_RECOMMENDATION


def test_production_tracking_failure_is_not_accepted_or_metered(monkeypatch):
    recorded = []
    queued = []
    monkeypatch.setenv("AI_POD_ENV", "production")
    monkeypatch.setenv("BILLING_USAGE_QUEUE_URL", "https://sqs.example/usage")
    monkeypatch.setattr(tracking, "push_tracking_event_to_sqs", lambda event: False)
    monkeypatch.setattr(tracking, "push_event", lambda event: queued.append(event))
    monkeypatch.setattr(tracking, "emit_usage_event", lambda *args: recorded.append(args))
    app.dependency_overrides[get_current_tenant] = lambda: "tenant_a"
    app.dependency_overrides[get_public_key_tenant] = lambda: "tenant_a"
    try:
        with TestClient(app) as client:
            response = client.post("/v1/track", json={
                "event_type": "view", "session_id": "s1", "product_id": "p1",
            })
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503
    assert queued == []
    assert recorded == []


def _event(**overrides):
    event = {
        "schema_version": 1,
        "event_id": str(uuid4()),
        "tenant_id": "tenant_a",
        "metric": "recommendation_personalized",
        "count": 1,
        "occurred_at": datetime(2026, 11, 1, tzinfo=timezone.utc).isoformat(),
    }
    event.update(overrides)
    return json.dumps(event)


@pytest.mark.parametrize("override", [
    {"count": 2}, {"metric": "purchase"}, {"tenant_id": "../other"},
    {"occurred_at": "2026-11-01T00:00:00"},
])
def test_worker_rejects_invalid_usage(override):
    with pytest.raises(ValueError):
        parse_usage_event(_event(**override))


class _Cursor:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class _Connection:
    def __init__(self):
        self.seen = set()
        self.daily = {}

    def transaction(self):
        return nullcontext()

    def execute(self, sql, args):
        if "INSERT INTO usage_events" in sql:
            event_id = args[0]
            if event_id in self.seen:
                return _Cursor(None)
            self.seen.add(event_id)
            return _Cursor((event_id,))
        key = args
        self.daily[key] = self.daily.get(key, 0) + 1
        return _Cursor(None)


def test_duplicate_sqs_delivery_increments_only_once():
    body = _event()
    conn = _Connection()
    assert process_usage_event(conn, body) is True
    assert process_usage_event(conn, body) is False
    assert list(conn.daily.values()) == [1]


def test_worker_acknowledges_only_committed_messages():
    valid = _event()
    deleted = []
    sqs = SimpleNamespace(
        receive_message=lambda **kwargs: {"Messages": [
            {"Body": valid, "ReceiptHandle": "good"},
            {"Body": "not json", "ReceiptHandle": "bad"},
        ]},
        delete_message=lambda **kwargs: deleted.append(kwargs["ReceiptHandle"]),
    )
    assert poll_once(sqs, _Connection(), "queue-url") == (2, 1)
    assert deleted == ["good"]
