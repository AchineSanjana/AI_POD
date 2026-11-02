"""Verified Paddle event handlers and local subscription access decisions."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable
from uuid import UUID

from fastapi import HTTPException

from billing_service.paddle import PLAN_LIMITS


@dataclass(frozen=True)
class VerifiedPaddleEvent:
    event_id: str
    event_type: str
    occurred_at: datetime
    data: dict[str, Any]


def parse_verified_event(raw_body: bytes) -> VerifiedPaddleEvent:
    """Parse only after the SDK has verified the raw payload signature."""
    try:
        document = json.loads(raw_body)
        event_id = document["event_id"]
        event_type = document["event_type"]
        occurred_at = datetime.fromisoformat(document["occurred_at"].replace("Z", "+00:00"))
        data = document["data"]
    except (json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError):
        raise HTTPException(status_code=400, detail="Malformed Paddle event") from None
    if (not isinstance(event_id, str) or not event_id or not isinstance(event_type, str)
            or not isinstance(data, dict) or occurred_at.tzinfo is None):
        raise HTTPException(status_code=400, detail="Malformed Paddle event")
    return VerifiedPaddleEvent(event_id, event_type, occurred_at, data)


def paid_access_granted(status: str, scheduled_change_action: str | None = None) -> bool:
    """Scheduled cancellation does not revoke access until Paddle changes status."""
    del scheduled_change_action
    return status in {"active", "trialing"}


def _timestamp(value: Any) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail="Invalid Paddle timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid Paddle timestamp") from None
    if parsed.tzinfo is None:
        raise HTTPException(status_code=400, detail="Invalid Paddle timestamp")
    return parsed.astimezone(timezone.utc)


def _checkout_intent_id(data: dict[str, Any]) -> str | None:
    custom = data.get("custom_data") or {}
    if not isinstance(custom, dict) or not custom.get("intent_id"):
        return None
    try:
        return str(UUID(str(custom["intent_id"])))
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid checkout intent ID") from None


def _ensure_customer(conn: Any, customer_id: str) -> None:
    if not customer_id.startswith("ctm_"):
        raise HTTPException(status_code=400, detail="Invalid Paddle customer ID")
    conn.execute(
        "INSERT INTO paddle_customers (customer_id) VALUES (%s) ON CONFLICT (customer_id) DO NOTHING",
        (customer_id,),
    )


def handle_customer_event(conn: Any, event: VerifiedPaddleEvent) -> str:
    customer_id = event.data.get("id")
    email = event.data.get("email")
    if (not isinstance(customer_id, str) or not customer_id.startswith("ctm_")
            or not isinstance(email, str) or "@" not in email):
        raise HTTPException(status_code=400, detail="Invalid Paddle customer")
    applied = conn.execute(
        "INSERT INTO paddle_customers AS c (customer_id, email, last_event_at) VALUES (%s, %s, %s) "
        "ON CONFLICT (customer_id) DO UPDATE SET email = EXCLUDED.email, "
        "last_event_at = EXCLUDED.last_event_at, updated_at = NOW() "
        "WHERE c.last_event_at IS NULL OR c.last_event_at < EXCLUDED.last_event_at "
        "RETURNING customer_id",
        (customer_id, email, event.occurred_at),
    ).fetchone()
    return "customer_synced" if applied else "stale"


def _subscription_item(data: dict[str, Any]) -> tuple[str, str]:
    items = data.get("items") or []
    if not isinstance(items, list) or not items or not isinstance(items[0], dict):
        raise HTTPException(status_code=400, detail="Paddle subscription item missing")
    price = items[0].get("price") or {}
    if not isinstance(price, dict):
        raise HTTPException(status_code=400, detail="Invalid Paddle subscription price")
    price_id, product_id = price.get("id"), price.get("product_id")
    if (not isinstance(price_id, str) or not price_id.startswith("pri_")
            or not isinstance(product_id, str) or not product_id.startswith("pro_")):
        raise HTTPException(status_code=400, detail="Invalid Paddle subscription price")
    return price_id, product_id


def _intent_tenant(conn: Any, data: dict[str, Any]) -> str | None:
    intent_id = _checkout_intent_id(data)
    if intent_id:
        row = conn.execute(
            "SELECT tenant_id FROM paddle_checkout_intents WHERE intent_id = %s", (intent_id,),
        ).fetchone()
        if row:
            return row["tenant_id"]
    subscription_id = data.get("id")
    transaction_id = data.get("transaction_id")
    row = conn.execute(
        "SELECT tenant_id FROM paddle_checkout_intents WHERE subscription_id = %s OR transaction_id = %s",
        (subscription_id, transaction_id),
    ).fetchone()
    return row["tenant_id"] if row else None


def _entitlement_status(status: str) -> str:
    if paid_access_granted(status):
        return status
    return "past_due" if status == "past_due" else "suspended"


def _plan_for_price(price_id: str, checkout_price_id: str, checkout_plan: str) -> str:
    if price_id == checkout_price_id:
        return checkout_plan
    for code in PLAN_LIMITS:
        for interval in ("MONTH", "YEAR"):
            if os.environ.get(f"PADDLE_SANDBOX_{code.upper()}_{interval}_PRICE_ID") == price_id:
                return code
    raise HTTPException(status_code=409, detail="Paddle subscription price is not in the configured catalog")


def _provision_if_ready(conn: Any, subscription_id: str) -> bool:
    """Grant after a verified trial or payment and current subscription state exist."""
    row = conn.execute(
        "SELECT i.tenant_id, i.plan_code, i.price_id AS checkout_price_id, "
        "s.price_id AS current_price_id, s.status, s.period_start, s.period_end "
        "FROM paddle_checkout_intents AS i JOIN paddle_subscriptions AS s "
        "ON s.subscription_id = i.subscription_id "
        "WHERE i.subscription_id = %s AND i.status IN ('paid', 'trialing') "
        "AND s.tenant_id = i.tenant_id "
        "ORDER BY i.created_at DESC LIMIT 1",
        (subscription_id,),
    ).fetchone()
    if not row:
        return False
    start, end = row["period_start"], row["period_end"]
    if not start or not end or end <= start:
        return False
    enterprise_price = conn.execute(
        "SELECT 1 FROM enterprise_requests WHERE tenant_id = %s AND price_id = %s "
        "AND status IN ('offered', 'accepted')",
        (row["tenant_id"], row["current_price_id"]),
    ).fetchone()
    plan_code = ("enterprise" if enterprise_price else
                 _plan_for_price(row["current_price_id"], row["checkout_price_id"], row["plan_code"]))
    if plan_code == "enterprise":
        quote = conn.execute(
            "SELECT request_id, included_personalized, included_events, rate_limit_rpm "
            "FROM enterprise_requests WHERE tenant_id = %s AND price_id = %s "
            "AND status IN ('offered', 'accepted') FOR UPDATE",
            (row["tenant_id"], row["current_price_id"]),
        ).fetchone()
        if not quote:
            raise HTTPException(status_code=409, detail="Enterprise quote does not match subscription")
        personalized, events, rpm = (
            quote["included_personalized"], quote["included_events"], quote["rate_limit_rpm"]
        )
    else:
        personalized, events, rpm = PLAN_LIMITS[plan_code]
    conn.execute(
        "INSERT INTO tenant_entitlements (tenant_id, plan_code, status, period_start, period_end, "
        "included_personalized, included_events, rate_limit_rpm, allow_overage) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, FALSE) "
        "ON CONFLICT (tenant_id) DO UPDATE SET plan_code = EXCLUDED.plan_code, status = EXCLUDED.status, "
        "period_start = EXCLUDED.period_start, period_end = EXCLUDED.period_end, "
        "included_personalized = EXCLUDED.included_personalized, included_events = EXCLUDED.included_events, "
        "rate_limit_rpm = EXCLUDED.rate_limit_rpm, revision = tenant_entitlements.revision + 1, updated_at = NOW()",
        (row["tenant_id"], plan_code, _entitlement_status(row["status"]),
         start.date(), end.date(), personalized, events, rpm),
    )
    if plan_code == "enterprise" and row["status"] in {"active", "trialing"}:
        conn.execute(
            "UPDATE enterprise_requests SET status = 'accepted', subscription_id = %s, "
            "updated_at = NOW() WHERE request_id = %s",
            (subscription_id, quote["request_id"]),
        )
    return True


def handle_subscription_event(conn: Any, event: VerifiedPaddleEvent) -> str:
    data = event.data
    subscription_id, customer_id, status = data.get("id"), data.get("customer_id"), data.get("status")
    if (not isinstance(subscription_id, str) or not subscription_id.startswith("sub_")
            or not isinstance(customer_id, str) or not isinstance(status, str)):
        raise HTTPException(status_code=400, detail="Invalid Paddle subscription")
    price_id, product_id = _subscription_item(data)
    _ensure_customer(conn, customer_id)
    linked_trial = False
    if status == "trialing":
        intent_id = _checkout_intent_id(data)
        if intent_id:
            intent = conn.execute(
                "SELECT tenant_id, price_id, status, subscription_id "
                "FROM paddle_checkout_intents WHERE intent_id = %s FOR UPDATE",
                (intent_id,),
            ).fetchone()
            if intent:
                if intent["subscription_id"] and intent["subscription_id"] != subscription_id:
                    raise HTTPException(status_code=409, detail="Paddle subscription does not match checkout intent")
                if intent["status"] == "pending":
                    if intent["price_id"] != price_id:
                        raise HTTPException(status_code=409, detail="Paddle subscription does not match checkout intent")
                    conn.execute(
                        "UPDATE paddle_checkout_intents SET status = 'trialing', "
                        "subscription_id = %s, last_event_at = %s, updated_at = NOW() "
                        "WHERE intent_id = %s",
                        (subscription_id, event.occurred_at, intent_id),
                    )
                    linked_trial = True
    scheduled = data.get("scheduled_change") or {}
    if not isinstance(scheduled, dict):
        raise HTTPException(status_code=400, detail="Invalid scheduled change")
    period = data.get("current_billing_period") or {}
    if not isinstance(period, dict):
        raise HTTPException(status_code=400, detail="Invalid billing period")
    start = _timestamp(period.get("starts_at"))
    end = _timestamp(period.get("ends_at"))
    if status == "trialing" and (not start or not end):
        start = _timestamp(data.get("started_at")) or event.occurred_at
        end = _timestamp(data.get("next_billed_at"))
    tenant_id = _intent_tenant(conn, data)
    existing = conn.execute(
        "SELECT tenant_id FROM paddle_subscriptions WHERE subscription_id = %s FOR UPDATE",
        (subscription_id,),
    ).fetchone()
    if existing and existing["tenant_id"] and tenant_id and existing["tenant_id"] != tenant_id:
        raise HTTPException(status_code=409, detail="Paddle subscription belongs to another tenant")
    applied = conn.execute(
        "INSERT INTO paddle_subscriptions AS s "
        "(subscription_id, customer_id, tenant_id, status, price_id, product_id, "
        "scheduled_change_action, scheduled_change_at, period_start, period_end, last_event_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (subscription_id) DO UPDATE SET "
        "customer_id = EXCLUDED.customer_id, tenant_id = COALESCE(EXCLUDED.tenant_id, s.tenant_id), "
        "status = EXCLUDED.status, price_id = EXCLUDED.price_id, product_id = EXCLUDED.product_id, "
        "scheduled_change_action = EXCLUDED.scheduled_change_action, "
        "scheduled_change_at = EXCLUDED.scheduled_change_at, "
        "period_start = COALESCE(EXCLUDED.period_start, s.period_start), "
        "period_end = COALESCE(EXCLUDED.period_end, s.period_end), "
        "last_event_at = EXCLUDED.last_event_at, updated_at = NOW() "
        "WHERE s.last_event_at < EXCLUDED.last_event_at "
        "RETURNING tenant_id",
        (subscription_id, customer_id, tenant_id, status, price_id, product_id,
         scheduled.get("action"), _timestamp(scheduled.get("effective_at")),
         start, end, event.occurred_at),
    ).fetchone()
    if not applied:
        linked_tenant = False
        if tenant_id:
            # An older event may be the first one carrying our checkout intent.
            # Link ownership without overwriting newer status or period data.
            linked_tenant = bool(conn.execute(
                "UPDATE paddle_subscriptions SET tenant_id = %s, updated_at = NOW() "
                "WHERE subscription_id = %s AND tenant_id IS NULL RETURNING subscription_id",
                (tenant_id, subscription_id),
            ).fetchone())
        if linked_trial or linked_tenant:
            _provision_if_ready(conn, subscription_id)
        return "stale"
    if applied["tenant_id"]:
        _provision_if_ready(conn, subscription_id)
    return "subscription_synced"


def _transaction_period(data: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
    period = data.get("billing_period") or data.get("current_billing_period") or {}
    if not isinstance(period, dict):
        raise HTTPException(status_code=409, detail="Paddle billing period missing")
    start = _timestamp(period.get("starts_at"))
    end = _timestamp(period.get("ends_at"))
    if start and end and end <= start:
        raise HTTPException(status_code=400, detail="Invalid Paddle billing period")
    return start, end


def handle_transaction_completed(conn: Any, event: VerifiedPaddleEvent) -> str:
    data = event.data
    intent_id = _checkout_intent_id(data)
    subscription_id = data.get("subscription_id")
    if (not intent_id or data.get("status") != "completed" or
            not isinstance(subscription_id, str) or not subscription_id.startswith("sub_")):
        return "ignored"
    intent = conn.execute(
        "SELECT tenant_id, plan_code, price_id, status, transaction_id FROM paddle_checkout_intents "
        "WHERE intent_id = %s FOR UPDATE", (intent_id,),
    ).fetchone()
    if not intent:
        return "ignored"
    items = data.get("items") or []
    if (len(items) != 1 or items[0].get("price", {}).get("id") != intent["price_id"]
            or items[0].get("quantity") != 1):
        raise HTTPException(status_code=409, detail="Paddle price does not match checkout intent")
    if intent["status"] == "paid":
        return "already_paid"
    start, end = _transaction_period(data)
    mirror = conn.execute(
        "SELECT customer_id, status, last_event_at, period_start, period_end, tenant_id "
        "FROM paddle_subscriptions WHERE subscription_id = %s FOR UPDATE", (subscription_id,),
    ).fetchone()
    if mirror and mirror["tenant_id"] and mirror["tenant_id"] != intent["tenant_id"]:
        raise HTTPException(status_code=409, detail="Paddle subscription belongs to another tenant")
    customer_id = data.get("customer_id")
    if mirror and customer_id and mirror["customer_id"] != customer_id:
        raise HTTPException(status_code=409, detail="Paddle customer does not match subscription")
    transaction_id = data.get("id")
    if not isinstance(transaction_id, str) or not transaction_id.startswith("txn_"):
        raise HTTPException(status_code=400, detail="Invalid Paddle transaction ID")
    conn.execute(
        "UPDATE paddle_checkout_intents SET status = 'paid', transaction_id = %s, subscription_id = %s, "
        "last_event_at = %s, updated_at = NOW() WHERE intent_id = %s",
        (transaction_id, subscription_id, event.occurred_at, intent_id),
    )
    if mirror:
        conn.execute(
            "UPDATE paddle_subscriptions SET tenant_id = %s, "
            "period_start = COALESCE(period_start, %s), period_end = COALESCE(period_end, %s), updated_at = NOW() "
            "WHERE subscription_id = %s AND (tenant_id IS NULL OR tenant_id = %s)",
            (intent["tenant_id"], start, end, subscription_id, intent["tenant_id"]),
        )
    return "activated" if _provision_if_ready(conn, subscription_id) else "awaiting_subscription"


HANDLERS: dict[str, Callable[[Any, VerifiedPaddleEvent], str]] = {
    "customer.created": handle_customer_event,
    "customer.updated": handle_customer_event,
    "subscription.created": handle_subscription_event,
    "subscription.updated": handle_subscription_event,
    "subscription.canceled": handle_subscription_event,
    "transaction.completed": handle_transaction_completed,
}


def dispatch_verified_event(conn: Any, event: VerifiedPaddleEvent) -> str:
    handler = HANDLERS.get(event.event_type)
    return handler(conn, event) if handler else "ignored"
