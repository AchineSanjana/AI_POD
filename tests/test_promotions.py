"""Promotion validity, customer ranking, and the offers route contract."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.api.app import app
from src.api import recommendations as recommendations_api
from src.api import catalog as catalog_api
from src.catalog.promotions import active_offer, normalize_offer_fields, rank_offers
from src.catalog import offer_signals
from src.catalog.service import add_product, list_products, update_product
from src.storage.local_storage import LocalStorage
from src.telemetry import reader as telemetry_reader


NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)


def _product(pid, category, offer_price=None, **extra):
    product = {"product_id": pid, "product_name": pid, "category": category,
            "price": 100.0, "offer_price": offer_price,
            "offer_start_at": "2026-12-01T00:00:00Z",
            "offer_end_at": "2026-12-10T00:00:00Z"}
    product.update(extra)
    return product


def test_offer_window_price_validation_and_removal():
    product = _product("p1", "Phones", 75.0)
    assert active_offer(product, now=NOW)["discount_percent"] == 25
    assert active_offer(product, now=datetime(2026, 11, 30, tzinfo=timezone.utc)) is None
    assert active_offer(product, now=datetime(2026, 12, 10, tzinfo=timezone.utc)) is None
    assert active_offer({**product, "price": 70}, now=NOW) is None
    assert active_offer({**product, "status": "archived"}, now=NOW) is None
    assert active_offer({**product, "in_stock": 0}, now=NOW) is None
    assert normalize_offer_fields({"offer_price": None}, 100.0, existing=product)["offer_price"] is None
    with pytest.raises(ValueError, match="lower than"):
        normalize_offer_fields({"offer_price": 100.0}, 100.0)
    with pytest.raises(ValueError, match="timezone"):
        normalize_offer_fields({"offer_price": 75, "offer_start_at": "2026-12-01"}, 100.0)


def test_rank_offers_prefers_customer_matches_and_excludes_invalid():
    products = {
        "p1": _product("p1", "Phones", 90),
        "p2": _product("p2", "Books", 50),
        "p3": _product("p3", "Phones", 80),
        "p4": _product("p4", "Phones", 60, offer_end_at="2026-12-04T00:00:00Z"),
    }
    ranked = rank_offers(products, [{"product_id": "p1"}], 4, now=NOW)
    assert [item["product_id"] for item in ranked] == ["p1", "p3", "p2"]
    assert all(item["offer"] for item in ranked)


def test_offer_order_changes_with_customer_history_and_live_purchase(tmp_path, monkeypatch):
    storage = LocalStorage(tmp_path)
    storage.write_file(
        "data/processed/demo/interactions.csv",
        b"customer_id,product_id,weight\nalice,backpack,4\nbob,router,4\n",
    )
    products = {
        "backpack": _product("backpack", "Bags", 75),
        "router": _product("router", "Networking", 75),
        "coffee": _product("coffee", "Kitchen", 75),
    }
    monkeypatch.setattr(offer_signals, "_BUFFER", [])
    alice = offer_signals.customer_offer_signals("demo", "alice", storage, now=NOW)
    bob = offer_signals.customer_offer_signals("demo", "bob", storage, now=NOW)
    assert rank_offers(products, [], 3, now=NOW, customer_signals=alice)[0]["product_id"] == "backpack"
    assert rank_offers(products, [], 3, now=NOW, customer_signals=bob)[0]["product_id"] == "router"

    offer_signals._BUFFER.append({
        "type": "event", "tenant_id": "demo", "customer_id": "alice",
        "product_id": "coffee", "event_type": "purchase", "ts": NOW.isoformat(),
    })
    after_purchase = offer_signals.customer_offer_signals("demo", "alice", storage, now=NOW)
    assert rank_offers(products, [], 3, now=NOW, customer_signals=after_purchase)[0]["product_id"] == "coffee"


def test_recent_click_changes_offer_order_without_retraining(tmp_path, monkeypatch):
    storage = LocalStorage(tmp_path)
    storage.write_file("data/processed/demo/interactions.csv",
                       ("customer_id,product_id,weight\n" + "alice,headphones,20\n" * 5).encode())
    products = {
        "headphones": _product("headphones", "Audio", 75),
        "lamp": _product("lamp", "Home", 75),
    }
    monkeypatch.setattr(offer_signals, "_BUFFER", [{
        "type": "event", "tenant_id": "demo", "customer_id": "alice",
        "product_id": "lamp", "event_type": "click", "ts": NOW.isoformat(),
    }])
    signals = offer_signals.customer_offer_signals("demo", "alice", storage, now=NOW)
    assert rank_offers(products, [{"product_id": "headphones"}], 2, now=NOW,
                       customer_signals=signals)[0]["product_id"] == "lamp"


def test_offer_signals_read_flushed_events_and_ignore_test_traffic(tmp_path, monkeypatch):
    storage = LocalStorage(tmp_path)
    records = [
        {"type": "event", "customer_id": "alice", "product_id": "book",
         "event_type": "click", "ts": NOW.isoformat(), "request_source": "live"},
        {"type": "event", "customer_id": "alice", "product_id": "lamp",
         "event_type": "purchase", "ts": NOW.isoformat(), "request_source": "test"},
        {"type": "event", "customer_id": "bob", "product_id": "router",
         "event_type": "purchase", "ts": NOW.isoformat(), "request_source": "live"},
    ]
    storage.write_file("data/telemetry/demo/2026-12-05/part-1.jsonl",
                       "\n".join(json.dumps(record) for record in records).encode())
    monkeypatch.setattr(offer_signals, "_BUFFER", [])
    signals = offer_signals.customer_offer_signals("demo", "alice", storage, now=NOW)
    assert signals == {"book": 12.0}


def test_catalog_offer_create_and_clear(tmp_path):
    storage = LocalStorage(tmp_path)
    created = add_product("e2e_offer_tenant", {
        "product_id": "p1", "product_name": "Phone", "category": "Phones",
        "price": 100, "offer_price": 75, "offer_label": "Weekend deal",
        "offer_start_at": "2026-01-01T00:00:00Z",
        "offer_end_at": "2030-01-01T00:00:00Z",
    }, storage=storage)
    assert created["offer"]["offer_price"] == 75
    listed, _ = list_products("e2e_offer_tenant", storage=storage)
    assert listed["items"][0]["offer"]["label"] == "Weekend deal"
    cleared = update_product("e2e_offer_tenant", "p1", {"offer_price": None}, storage=storage)
    assert cleared["offer"] is None


def test_offers_route_uses_tenant_catalog_and_marks_fallback(monkeypatch):
    monkeypatch.setattr(recommendations_api, "get_active_catalog", lambda tenant: {
        "p1": _product("p1", "Phones", 75, offer_start_at="2026-01-01T00:00:00Z",
                       offer_end_at="2030-01-01T00:00:00Z"),
        "p2": _product("p2", "Books", None),
    })
    monkeypatch.setattr(recommendations_api, "_recommend_for_customer",
                        lambda tenant, customer, count: ([{"product_id": "p1"}], True, "unknown_customer"))
    monkeypatch.setattr(recommendations_api, "record_recommendation", lambda **kwargs: None)
    response = TestClient(app).get("/v1/recommendations/offers", params={"customer_id": "visitor-1"},
                                   headers={"X-API-Key": "pk-telco-xxxx"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["fallback"] is True
    assert payload["reason"] == "unknown_customer"
    assert [item["product_id"] for item in payload["recommendations"]] == ["p1"]
    assert payload["recommendations"][0]["offer"]["offer_price"] == 75


def test_public_catalog_lists_products_without_exposing_all_promotions(monkeypatch):
    monkeypatch.setattr(catalog_api, "get_active_catalog", lambda tenant: {
        "p1": {"product_id": "p1", "product_name": "Phone", "category": "Phones",
               "price": 100, "offer_price": 75, "offer_label": "Private campaign"},
        "p2": {"product_id": "p2", "product_name": "Book", "category": "Books", "price": 20},
    })
    client = TestClient(app)
    response = client.get("/v1/catalog/public", headers={"X-API-Key": "pk-telco-xxxx"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2
    assert {item["product_id"] for item in payload["items"]} == {"p1", "p2"}
    assert all("offer_price" not in item and "offer_label" not in item for item in payload["items"])
    assert client.get("/v1/catalog/public").status_code in (401, 403)


def test_offer_ctr_counts_only_clicks_from_served_offer_responses(monkeypatch):
    records = [
        {"type": "recommendation", "kind": "offer", "rec_id": "served-1"},
        {"type": "recommendation", "kind": "offer", "rec_id": "served-2"},
        {"type": "event", "event_type": "click", "source": "offer", "rec_id": "served-1"},
        {"type": "event", "event_type": "click", "source": "offer", "rec_id": "unrelated"},
    ]
    storage = SimpleNamespace(
        list_files=lambda prefix: [prefix + "part.jsonl"],
        read_file=lambda path: "\n".join(json.dumps(record) for record in records).encode(),
    )
    monkeypatch.setattr(telemetry_reader, "get_active_catalog", lambda *args, **kwargs: {})
    monkeypatch.setattr(telemetry_reader, "_get_product_names", lambda *args, **kwargs: {})
    result = telemetry_reader.get_tenant_telemetry("offer_test", days=1, storage=storage, use_cache=False)
    assert result["offer_requests"] == 2
    assert result["offer_clicks"] == 2
    assert result["offer_ctr"] == 0.5
