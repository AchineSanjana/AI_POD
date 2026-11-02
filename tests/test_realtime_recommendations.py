"""A tracked action changes the next recommendation response without retraining."""

import pandas as pd
import boto3
from fastapi.testclient import TestClient
from moto import mock_aws

from src.api.app import app
from src.api.tracking import clear_queue
from src.realtime.activity import _dynamo_table, recent_activity, record_activity
from src.realtime.ranking import rerank


def test_recent_view_keeps_viewed_product_and_promotes_related_product():
    catalog = pd.DataFrame([
        {"product_id": "tea-a", "product_name": "Tea A", "category": "tea"},
        {"product_id": "coffee", "product_name": "Coffee", "category": "coffee"},
        {"product_id": "tea-b", "product_name": "Tea B", "category": "tea"},
    ])
    base = [
        {"rank": 1, "product_id": "tea-a", "product_name": "Tea A", "category": "tea"},
        {"rank": 2, "product_id": "coffee", "product_name": "Coffee", "category": "coffee"},
    ]
    result = rerank(base, catalog, [{"event_type": "view", "product_id": "tea-a"}], 3)
    assert [item["product_id"] for item in result] == ["tea-a", "tea-b", "coffee"]


def test_detail_page_context_promotes_related_items_without_any_previous_event():
    catalog = pd.DataFrame([
        {"product_id": "shirt-blue", "product_name": "Blue shirt", "category": "clothing", "brand": "Acme"},
        {"product_id": "shoes", "product_name": "Shoes", "category": "footwear", "brand": "Else"},
        {"product_id": "shirt-red", "product_name": "Red shirt", "category": "clothing", "brand": "Acme"},
        {"product_id": "jacket", "product_name": "Jacket", "category": "clothing", "brand": "Else"},
    ])
    base = [
        {"rank": 1, "product_id": "shirt-blue", "product_name": "Blue shirt", "category": "clothing"},
        {"rank": 2, "product_id": "shoes", "product_name": "Shoes", "category": "footwear"},
    ]
    result = rerank(base, catalog, [], 3, context_product_id="shirt-blue")
    assert [item["product_id"] for item in result] == ["shirt-red", "jacket", "shoes"]


def test_detail_page_api_uses_context_and_general_list_keeps_viewed_product(monkeypatch):
    monkeypatch.setenv("AI_POD_ENV", "development")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("REALTIME_PERSONALIZATION_ENABLED", "true")
    clear_queue()
    key = {"X-API-Key": "pk-telco-xxxx", "X-Session-ID": "detail_page_session_42"}
    try:
        with TestClient(app) as client:
            detail = client.get(
                "/v1/recommendations?customer_id=guest&context_product_id=InternetService_Fiber&top_n=5",
                headers=key,
            )
            assert detail.status_code == 200
            detail_ids = [item["product_id"] for item in detail.json()["recommendations"]]
            assert "InternetService_Fiber" not in detail_ids
            assert "InternetService_DSL" in detail_ids

            assert client.post("/v1/track", headers=key, json={
                "event_type": "view", "session_id": "detail_page_session_42",
                "product_id": "InternetService_Fiber",
            }).status_code == 202
            general = client.get("/v1/recommendations?customer_id=guest&top_n=5", headers=key)
            assert general.status_code == 200
            assert "InternetService_Fiber" in [item["product_id"] for item in general.json()["recommendations"]]
    finally:
        clear_queue()


def test_tracking_view_affects_next_session_recommendation(monkeypatch):
    monkeypatch.setenv("AI_POD_ENV", "development")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("REALTIME_PERSONALIZATION_ENABLED", "true")
    clear_queue()
    key = {"X-API-Key": "pk-telco-xxxx"}
    session = "realtime_test_session_42"
    try:
        with TestClient(app) as client:
            tracked = client.post("/v1/track", headers=key, json={
                "event_type": "view", "session_id": session,
                "customer_id": None, "product_id": "InternetService_Fiber",
            })
            assert tracked.status_code == 202
            response = client.get(
                "/v1/recommendations?customer_id=guest&top_n=5",
                headers={**key, "X-Session-ID": session},
            )
            assert response.status_code == 200
            assert response.headers["cache-control"] == "private, no-store"
            body = response.json()
            assert body["fallback"] is True
            assert body["recommendations"]
            assert body["recommendations"][0]["category"] == "Core"
            assert body["recommendations"][0]["product_id"] == "InternetService_Fiber"
    finally:
        clear_queue()


def test_activity_is_tenant_scoped_and_disabled_in_deployed_mode_without_table(monkeypatch):
    monkeypatch.setenv("AI_POD_ENV", "development")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("REALTIME_PERSONALIZATION_ENABLED", "true")
    clear_queue()
    event = {"tenant_id": "tenant_a", "session_id": "same_session", "customer_id": None,
             "event_type": "click", "product_id": "item_a"}
    assert record_activity(event)
    assert recent_activity("tenant_a", "same_session", None)
    assert recent_activity("tenant_b", "same_session", None) == []
    monkeypatch.setenv("AI_POD_ENV", "production")
    monkeypatch.delenv("REALTIME_ACTIVITY_TABLE", raising=False)
    assert recent_activity("tenant_a", "same_session", None) == []
    clear_queue()


def test_click_event_is_accepted_by_tracking_api(monkeypatch):
    monkeypatch.setenv("AI_POD_ENV", "development")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    clear_queue()
    try:
        with TestClient(app) as client:
            response = client.post("/v1/track", headers={"X-API-Key": "pk-telco-xxxx"}, json={
                "event_type": "click", "session_id": "click_session", "product_id": "PhoneService"
            })
        assert response.status_code == 202
    finally:
        clear_queue()


def test_deployed_replicas_can_read_shared_recent_activity(monkeypatch):
    monkeypatch.setenv("AI_POD_ENV", "production")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("REALTIME_PERSONALIZATION_ENABLED", "true")
    monkeypatch.setenv("REALTIME_ACTIVITY_TABLE", "realtime-test")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    _dynamo_table.cache_clear()
    with mock_aws():
        boto3.client("dynamodb", region_name="us-east-1").create_table(
            TableName="realtime-test", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": "subject", "AttributeType": "S"},
                {"AttributeName": "event_key", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "subject", "KeyType": "HASH"},
                {"AttributeName": "event_key", "KeyType": "RANGE"},
            ],
        )
        event = {"tenant_id": "tenant_a", "session_id": "session_1", "customer_id": "customer_1",
                 "event_type": "view", "product_id": "product_1"}
        assert record_activity(event)
        assert recent_activity("tenant_a", "session_1", "customer_1")[0]["product_id"] == "product_1"
        assert recent_activity("tenant_b", "session_1", "customer_1") == []
    _dynamo_table.cache_clear()
