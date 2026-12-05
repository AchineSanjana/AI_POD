"""Replay failed sandbox notifications for completed local checkout intents.

This repairs a local tunnel outage without creating another transaction or
granting access from an unsigned browser redirect. Paddle still sends signed
notifications through the normal webhook handler.
"""

from __future__ import annotations

import os
from urllib.parse import urlencode

import psycopg

from billing_service.paddle import checkout_transaction_status
from billing_service.sync_webhook import _request


def failed_fulfillment_notifications(notifications: list[dict]) -> list[str]:
    """Replay subscription state before payment; the handler accepts either order."""
    ids = []
    for event_type in ("subscription.created", "transaction.completed"):
        ids.extend(
            item["id"] for item in notifications
            if item.get("type") == event_type
            and item.get("status") == "failed"
            and item.get("origin") == "event"
            and isinstance(item.get("id"), str)
            and item["id"].startswith("ntf_")
        )
    return ids


def replay_pending() -> int:
    if os.environ.get("PADDLE_ENV") != "sandbox":
        raise RuntimeError("This recovery command is sandbox-only")
    key = os.environ.get("PADDLE_SANDBOX_API_KEY", "")
    setting_id = os.environ.get("PADDLE_SANDBOX_NOTIFICATION_SETTING_ID", "")
    dsn = os.environ.get("BILLING_DATABASE_URL", "")
    if not key.startswith("pdl_sdbx_apikey_") or not setting_id.startswith("ntfset_") or not dsn:
        raise RuntimeError("Sandbox notification or database configuration is incomplete")

    with psycopg.connect(dsn) as conn:
        rows = conn.execute(
            "SELECT tenant_id, transaction_id FROM paddle_checkout_intents "
            "WHERE status = 'pending' AND transaction_id IS NOT NULL "
            "AND created_at > NOW() - INTERVAL '90 days' "
            "ORDER BY created_at DESC LIMIT 100"
        ).fetchall()

    replayed = 0
    for tenant_id, transaction_id in rows:
        if checkout_transaction_status(transaction_id) != "completed":
            continue
        query = urlencode({"filter": transaction_id, "notification_setting_id": setting_id})
        notifications = _request(
            "GET", f"https://sandbox-api.paddle.com/notifications?{query}", key
        )
        ids = failed_fulfillment_notifications(
            [item for item in notifications if item.get("notification_setting_id") == setting_id]
        )
        if not ids:
            print(f"{tenant_id}: completed checkout has no failed notification to replay")
            continue
        for notification_id in ids:
            _request(
                "POST",
                f"https://sandbox-api.paddle.com/notifications/{notification_id}/replay",
                key,
                {},
            )
            replayed += 1
        print(f"{tenant_id}: requested {len(ids)} signed notification replay(s)")
    return replayed


if __name__ == "__main__":
    count = replay_pending()
    print(f"Requested {count} replay(s). Check Paddle delivery and local plan status.")
