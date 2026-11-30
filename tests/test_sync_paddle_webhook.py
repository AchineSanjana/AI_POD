"""Local tunnel sync updates only the destination URL of the existing setting."""

import pytest

from billing_service import sync_webhook


def test_sync_webhook_preserves_existing_events_and_secret(monkeypatch):
    monkeypatch.setenv("PADDLE_ENV", "sandbox")
    monkeypatch.setenv("PADDLE_SANDBOX_API_KEY", "pdl_sdbx_apikey_test")
    monkeypatch.setenv("PADDLE_SANDBOX_NOTIFICATION_SETTING_ID", "ntfset_test")
    monkeypatch.setenv("PADDLE_SANDBOX_WEBHOOK_SECRET", "pdl_ntfset_test")
    calls = []

    def request(method, url, key, payload=None):
        calls.append((method, payload))
        if method == "GET":
            return {"type": "url", "active": True, "endpoint_secret_key": "pdl_ntfset_test",
                    "traffic_source": "platform", "destination": "https://old.trycloudflare.com/v1/paddle/webhook",
                    "subscribed_events": [{"name": name} for name in sync_webhook.REQUIRED_EVENTS]}
        return {"destination": payload["destination"]}

    monkeypatch.setattr(sync_webhook, "_request", request)
    destination = "https://new.trycloudflare.com/v1/paddle/webhook"
    assert sync_webhook.sync_webhook(destination)
    assert calls == [("GET", None), ("PATCH", {"destination": destination})]


def test_sync_webhook_rejects_untrusted_endpoint():
    with pytest.raises(ValueError):
        sync_webhook.sync_webhook("https://example.com/v1/paddle/webhook")
