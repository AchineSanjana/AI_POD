"""Point the existing sandbox notification destination at this local tunnel."""

from __future__ import annotations

import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

REQUIRED_EVENTS = {
    "customer.created", "customer.updated", "subscription.created",
    "subscription.updated", "subscription.canceled", "transaction.completed",
}


def _request(method: str, url: str, key: str, payload: dict | None = None) -> dict:
    body = json.dumps(payload).encode() if payload is not None else None
    request = Request(url, data=body, method=method, headers={
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    })
    try:
        with urlopen(request, timeout=15) as response:
            return json.load(response)["data"]
    except HTTPError as exc:
        try:
            code = json.load(exc).get("error", {}).get("code", "unknown")
        except (ValueError, OSError):
            code = "unknown"
        raise RuntimeError(f"Paddle notification setting {method} failed: HTTP {exc.code}, {code}") from exc
    except URLError as exc:
        raise RuntimeError("Paddle sandbox API is unreachable") from exc


def sync_webhook(destination: str) -> bool:
    parsed = urlparse(destination)
    if (parsed.scheme != "https" or not parsed.hostname or
            not parsed.hostname.endswith(".trycloudflare.com") or
            parsed.path != "/v1/paddle/webhook" or parsed.query or parsed.fragment):
        raise ValueError("Expected an HTTPS Quick Tunnel webhook URL")
    if os.environ.get("PADDLE_ENV") != "sandbox":
        raise ValueError("PADDLE_ENV must be sandbox")
    key = os.environ.get("PADDLE_SANDBOX_API_KEY", "")
    setting_id = os.environ.get("PADDLE_SANDBOX_NOTIFICATION_SETTING_ID", "")
    secret = os.environ.get("PADDLE_SANDBOX_WEBHOOK_SECRET", "")
    if not key.startswith("pdl_sdbx_apikey_") or not setting_id.startswith("ntfset_") or not secret:
        raise ValueError("Sandbox notification credentials are incomplete")
    url = f"https://sandbox-api.paddle.com/notification-settings/{setting_id}"
    setting = _request("GET", url, key)
    if setting.get("type") != "url" or not setting.get("active"):
        raise ValueError("The sandbox webhook destination must be an active URL")
    if setting.get("endpoint_secret_key") != secret:
        raise ValueError("The notification signing secret does not match this billing service")
    subscribed = {event.get("name") for event in setting.get("subscribed_events", [])}
    if not REQUIRED_EVENTS.issubset(subscribed):
        raise ValueError("The notification destination is missing fulfillment events")
    if setting.get("traffic_source") not in {"platform", "all"}:
        raise ValueError("The notification destination does not receive platform events")
    if setting.get("destination") == destination:
        return False
    updated = _request("PATCH", url, key, {"destination": destination})
    if updated.get("destination") != destination:
        raise RuntimeError("Paddle did not confirm the new webhook URL")
    return True


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m billing_service.sync_webhook https://<tunnel>/v1/paddle/webhook")
    changed = sync_webhook(sys.argv[1])
    print("Sandbox webhook destination updated." if changed else "Sandbox webhook destination is current.")
