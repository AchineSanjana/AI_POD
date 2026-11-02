"""Billing entitlements and Paddle sandbox checkout API.

Internal routes require a service token. The public payment route accepts
Paddle's signed server notifications. Sandbox checkout never charges a real card.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel

from billing_service.paddle import PLAN_LIMITS, catalog_config, checkout_config, verify_signature

app = FastAPI(title="AI-POD Billing Read API", docs_url=None, redoc_url=None, openapi_url=None)

METRICS = (
    "recommendation_personalized",
    "recommendation_fallback",
    "recommendation_empty",
    "tracked_event",
)


class TrialSelection(BaseModel):
    package_preference: str


class BusinessLink(BaseModel):
    billing_account_id: str


class SandboxCheckoutRequest(BaseModel):
    plan_code: str
    interval: str = "month"


def require_internal_token(x_internal_token: str | None = Header(None)) -> None:
    expected = os.environ.get("BILLING_INTERNAL_TOKEN", "")
    if len(expected) < 32:
        raise HTTPException(status_code=503, detail="Billing service is not configured")
    if not x_internal_token or not hmac.compare_digest(x_internal_token, expected):
        raise HTTPException(status_code=401, detail="Invalid internal token")


@app.get("/v1/internal/paddle/catalog")
def paddle_catalog(_: None = Depends(require_internal_token)) -> dict[str, object]:
    try:
        return catalog_config()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def get_connection():
    import psycopg
    from psycopg.rows import dict_row

    dsn = os.environ.get("BILLING_DATABASE_URL", "")
    if not dsn:
        raise HTTPException(status_code=503, detail="Billing database is not configured")
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        yield conn


def sign_payload(payload: dict[str, Any], secret: str) -> str:
    message = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def get_tenant_snapshot(conn: Any, tenant_id: str, now: datetime | None = None) -> dict[str, Any]:
    link = conn.execute(
        "SELECT billing_account_id FROM billing_account_tenants WHERE tenant_id = %s",
        (tenant_id,),
    ).fetchone()
    owner_id = link["billing_account_id"] if link else tenant_id
    policy = conn.execute(
        "SELECT tenant_id, plan_code, status, period_start, period_end, "
        "included_personalized, included_events, rate_limit_rpm, allow_overage, "
        "spend_cap_usd_cents, revision FROM tenant_entitlements WHERE tenant_id = %s",
        (owner_id,),
    ).fetchone()
    if policy is None:
        raise HTTPException(status_code=404, detail="Tenant entitlement not found")
    rows = conn.execute(
        "SELECT metric, COALESCE(SUM(total), 0) AS total FROM daily_usage "
        "WHERE (tenant_id = %s OR tenant_id IN "
        "(SELECT tenant_id FROM billing_account_tenants WHERE billing_account_id = %s)) "
        "AND usage_date >= %s AND usage_date < %s GROUP BY metric",
        (owner_id, owner_id, policy["period_start"], policy["period_end"]),
    ).fetchall()
    totals = {metric: 0 for metric in METRICS}
    totals.update({row["metric"]: int(row["total"]) for row in rows})
    issued = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    snapshot = {
        "schema_version": 1,
        "tenant_id": tenant_id,
        "billing_account_id": owner_id,
        "plan_code": policy["plan_code"],
        "status": policy["status"],
        "period_start": policy["period_start"].isoformat(),
        "period_end": policy["period_end"].isoformat(),
        "included_personalized": int(policy["included_personalized"]),
        "included_events": int(policy["included_events"]),
        "rate_limit_rpm": int(policy["rate_limit_rpm"]),
        "allow_overage": bool(policy["allow_overage"]),
        "spend_cap_usd_cents": policy["spend_cap_usd_cents"],
        "revision": int(policy["revision"]),
        "usage": totals,
        "observed_at": issued.isoformat(),
        "expires_at": (issued + timedelta(seconds=60)).isoformat(),
    }
    if policy["plan_code"] == "trial":
        trial = conn.execute(
            "SELECT grant_id, package_preference, started_at, expires_at "
            "FROM trial_grants WHERE tenant_id = %s", (owner_id,),
        ).fetchone()
        if trial:
            snapshot["trial_grant_id"] = str(trial["grant_id"])
            snapshot["trial_package_preference"] = trial["package_preference"]
            snapshot["trial_started_at"] = trial["started_at"].isoformat()
            snapshot["trial_expires_at"] = trial["expires_at"].isoformat()
    return snapshot


@app.post("/v1/internal/tenants/{tenant_id}/billing-account")
def link_business(
    tenant_id: str,
    link: BusinessLink,
    _: None = Depends(require_internal_token),
    conn: Any = Depends(get_connection),
) -> dict[str, str]:
    """Bind a new business to an existing package; never reparent it."""
    import re
    owner = link.billing_account_id
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant_id) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", owner) or tenant_id == owner:
        raise HTTPException(status_code=400, detail="Invalid business linkage")
    with conn.transaction():
        entitlement = conn.execute(
            "SELECT tenant_id FROM tenant_entitlements WHERE tenant_id = %s FOR UPDATE", (owner,),
        ).fetchone()
        if not entitlement:
            raise HTTPException(status_code=409, detail="Activate an account package first")
        collision = conn.execute(
            "SELECT tenant_id FROM tenant_entitlements WHERE tenant_id = %s", (tenant_id,),
        ).fetchone()
        if collision:
            raise HTTPException(status_code=409, detail="Business already has a package")
        existing = conn.execute(
            "SELECT billing_account_id FROM billing_account_tenants WHERE tenant_id = %s FOR UPDATE", (tenant_id,),
        ).fetchone()
        if existing and existing["billing_account_id"] != owner:
            raise HTTPException(status_code=409, detail="Business belongs to another billing account")
        conn.execute(
            "INSERT INTO billing_account_tenants (tenant_id, billing_account_id) VALUES (%s, %s) "
            "ON CONFLICT (tenant_id) DO NOTHING", (tenant_id, owner),
        )
    return {"tenant_id": tenant_id, "billing_account_id": owner}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/v1/internal/tenants/{tenant_id}/entitlements")
def read_entitlement(
    tenant_id: str,
    _: None = Depends(require_internal_token),
    conn: Any = Depends(get_connection),
) -> dict[str, Any]:
    secret = os.environ.get("BILLING_SIGNING_SECRET", "")
    if len(secret) < 32:
        raise HTTPException(status_code=503, detail="Billing signing secret is not configured")
    snapshot = get_tenant_snapshot(conn, tenant_id)
    return {"payload": snapshot, "signature": sign_payload(snapshot, secret)}


@app.post("/v1/internal/tenants/{tenant_id}/trial")
def activate_trial(
    tenant_id: str,
    selection: TrialSelection,
    _: None = Depends(require_internal_token),
    conn: Any = Depends(get_connection),
) -> dict[str, Any]:
    """Create one trial grant per tenant; retries never reset its clock."""
    if selection.package_preference not in {"starter", "growth"}:
        raise HTTPException(status_code=400, detail="Choose starter or growth")
    secret = os.environ.get("BILLING_SIGNING_SECRET", "")
    if len(secret) < 32:
        raise HTTPException(status_code=503, detail="Billing signing secret is not configured")
    now = datetime.now(timezone.utc)
    end = now + timedelta(days=14)
    with conn.transaction():
        linked = conn.execute(
            "SELECT billing_account_id FROM billing_account_tenants WHERE tenant_id = %s", (tenant_id,),
        ).fetchone()
        if linked:
            raise HTTPException(status_code=409, detail="Trial belongs to the company account")
        existing = conn.execute(
            "SELECT plan_code, status FROM tenant_entitlements WHERE tenant_id = %s FOR UPDATE",
            (tenant_id,),
        ).fetchone()
        if existing and existing["plan_code"] != "trial":
            raise HTTPException(status_code=409, detail="This company already has a package")
        grant = conn.execute(
            "INSERT INTO trial_grants (tenant_id, grant_id, package_preference, started_at, expires_at) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (tenant_id) DO NOTHING "
            "RETURNING grant_id, package_preference, started_at, expires_at",
            (tenant_id, uuid.uuid4(), selection.package_preference, now, end),
        ).fetchone()
        if grant is None:
            grant = conn.execute(
                "SELECT grant_id, package_preference, started_at, expires_at "
                "FROM trial_grants WHERE tenant_id = %s", (tenant_id,),
            ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO tenant_entitlements (tenant_id, plan_code, status, period_start, period_end, "
                "included_personalized, included_events, rate_limit_rpm, allow_overage) "
                "VALUES (%s, 'trial', 'trialing', %s, %s, 5000, 50000, 20, FALSE) "
                "ON CONFLICT (tenant_id) DO NOTHING",
                (tenant_id, grant["started_at"].date(), grant["expires_at"].date() + timedelta(days=1)),
            )
    snapshot = get_tenant_snapshot(conn, tenant_id)
    return {"payload": snapshot, "signature": sign_payload(snapshot, secret)}


@app.post("/v1/internal/tenants/{tenant_id}/paddle/checkout")
def create_paddle_checkout(
    tenant_id: str,
    details: SandboxCheckoutRequest,
    _: None = Depends(require_internal_token),
    conn: Any = Depends(get_connection),
) -> dict[str, str]:
    """Bind an unguessable checkout intent to one owner and catalog price."""
    import re

    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant_id):
        raise HTTPException(status_code=400, detail="Invalid tenant")
    try:
        token, price_id = checkout_config(details.plan_code, details.interval)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if conn.execute("SELECT 1 FROM billing_account_tenants WHERE tenant_id = %s", (tenant_id,)).fetchone():
        raise HTTPException(status_code=409, detail="Checkout belongs to the company account")
    existing = conn.execute("SELECT status FROM tenant_entitlements WHERE tenant_id = %s", (tenant_id,)).fetchone()
    if existing and existing["status"] == "active":
        raise HTTPException(status_code=409, detail="An active package already exists")
    intent_id = uuid.uuid4()
    conn.execute(
        "INSERT INTO paddle_checkout_intents (intent_id, tenant_id, plan_code, price_id) VALUES (%s, %s, %s, %s)",
        (intent_id, tenant_id, details.plan_code, price_id),
    )
    return {"intent_id": str(intent_id), "client_token": token, "price_id": price_id,
            "environment": "sandbox"}


def _event_period(data: dict[str, Any]) -> tuple[Any, Any]:
    period = data.get("current_billing_period") or data.get("billing_period") or {}
    try:
        start = datetime.fromisoformat(period["starts_at"].replace("Z", "+00:00")).date()
        end = datetime.fromisoformat(period["ends_at"].replace("Z", "+00:00")).date()
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=409, detail="Paddle billing period missing") from None
    if end <= start:
        raise HTTPException(status_code=409, detail="Invalid Paddle billing period")
    return start, end


@app.post("/v1/paddle/webhook", include_in_schema=False)
async def paddle_webhook(request: Request, conn: Any = Depends(get_connection)) -> dict[str, str]:
    body = await request.body()
    if len(body) > 256_000:
        raise HTTPException(status_code=413, detail="Webhook too large")
    secret = os.environ.get("PADDLE_SANDBOX_WEBHOOK_SECRET", "")
    if not verify_signature(body, request.headers.get("paddle-signature", ""), secret):
        raise HTTPException(status_code=401, detail="Invalid Paddle signature")
    try:
        event = json.loads(body)
        event_id = event["event_id"]
        event_type = event["event_type"]
        occurred_at = datetime.fromisoformat(event["occurred_at"].replace("Z", "+00:00"))
        data = event["data"]
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Malformed Paddle event") from None
    if not isinstance(data, dict) or not isinstance(event_id, str):
        raise HTTPException(status_code=400, detail="Malformed Paddle event")
    with conn.transaction():
        inserted = conn.execute(
            "INSERT INTO paddle_webhook_events (event_id, event_type, occurred_at) VALUES (%s, %s, %s) "
            "ON CONFLICT (event_id) DO NOTHING RETURNING event_id",
            (event_id, event_type, occurred_at),
        ).fetchone()
        if not inserted:
            return {"status": "duplicate"}
        if event_type == "transaction.completed":
            intent_id = (data.get("custom_data") or {}).get("intent_id")
            if not intent_id or data.get("status") != "completed" or not data.get("subscription_id"):
                return {"status": "ignored"}
            intent = conn.execute(
                "SELECT tenant_id, plan_code, price_id, status, transaction_id FROM paddle_checkout_intents "
                "WHERE intent_id = %s FOR UPDATE", (intent_id,),
            ).fetchone()
            if not intent:
                return {"status": "ignored"}
            items = data.get("items") or []
            if (len(items) != 1 or items[0].get("price", {}).get("id") != intent["price_id"]
                    or items[0].get("quantity") != 1):
                raise HTTPException(status_code=409, detail="Paddle price does not match checkout intent")
            if intent["status"] == "paid":
                return {"status": "already_paid"}
            start, end = _event_period(data)
            personalized, events, rpm = PLAN_LIMITS[intent["plan_code"]]
            conn.execute(
                "INSERT INTO tenant_entitlements (tenant_id, plan_code, status, period_start, period_end, "
                "included_personalized, included_events, rate_limit_rpm, allow_overage) "
                "VALUES (%s, %s, 'active', %s, %s, %s, %s, %s, FALSE) "
                "ON CONFLICT (tenant_id) DO UPDATE SET plan_code = EXCLUDED.plan_code, status = 'active', "
                "period_start = EXCLUDED.period_start, period_end = EXCLUDED.period_end, "
                "included_personalized = EXCLUDED.included_personalized, included_events = EXCLUDED.included_events, "
                "rate_limit_rpm = EXCLUDED.rate_limit_rpm, revision = tenant_entitlements.revision + 1, updated_at = NOW()",
                (intent["tenant_id"], intent["plan_code"], start, end, personalized, events, rpm),
            )
            conn.execute(
                "UPDATE paddle_checkout_intents SET status = 'paid', transaction_id = %s, subscription_id = %s, "
                "last_event_at = %s, updated_at = NOW() WHERE intent_id = %s",
                (data["id"], data["subscription_id"], occurred_at, intent_id),
            )
            return {"status": "activated"}
        if event_type in {"subscription.updated", "subscription.canceled"}:
            subscription_id = data.get("id")
            intent = conn.execute(
                "SELECT intent_id, tenant_id, plan_code, last_event_at FROM paddle_checkout_intents "
                "WHERE subscription_id = %s FOR UPDATE", (subscription_id,),
            ).fetchone()
            if not intent or (intent["last_event_at"] and intent["last_event_at"] >= occurred_at):
                return {"status": "ignored"}
            mapped = {"active": "active", "past_due": "past_due", "paused": "suspended", "canceled": "suspended"}
            status = mapped.get(data.get("status"))
            if not status:
                return {"status": "ignored"}
            if status == "active":
                start, end = _event_period(data)
                conn.execute(
                    "UPDATE tenant_entitlements SET status = %s, period_start = %s, period_end = %s, "
                    "revision = revision + 1, updated_at = NOW() WHERE tenant_id = %s",
                    (status, start, end, intent["tenant_id"]),
                )
            else:
                conn.execute(
                    "UPDATE tenant_entitlements SET status = %s, revision = revision + 1, "
                    "updated_at = NOW() WHERE tenant_id = %s", (status, intent["tenant_id"]),
                )
            conn.execute(
                "UPDATE paddle_checkout_intents SET last_event_at = %s, updated_at = NOW() WHERE intent_id = %s",
                (occurred_at, intent["intent_id"]),
            )
            return {"status": status}
        return {"status": "ignored"}
