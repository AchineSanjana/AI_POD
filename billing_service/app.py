"""Billing entitlements and PayHere sandbox checkout API.

Internal routes require a service token. The only public payment route accepts
PayHere's signed server notifications. Sandbox checkout never charges a real card.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

from billing_service.payhere import (
    SANDBOX_CHECKOUT_URL, SANDBOX_PLANS, checkout_hash,
    merchant_settings, plan_amount, valid_notification,
)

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
    email: str
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    phone: str = Field(min_length=7, max_length=20)
    address: str = Field(min_length=1, max_length=160)
    city: str = Field(min_length=1, max_length=80)
    country: str = "Sri Lanka"


def require_internal_token(x_internal_token: str | None = Header(None)) -> None:
    expected = os.environ.get("BILLING_INTERNAL_TOKEN", "")
    if len(expected) < 32:
        raise HTTPException(status_code=503, detail="Billing service is not configured")
    if not x_internal_token or not hmac.compare_digest(x_internal_token, expected):
        raise HTTPException(status_code=401, detail="Invalid internal token")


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


@app.post("/v1/internal/tenants/{tenant_id}/payhere/checkout")
def create_sandbox_checkout(
    tenant_id: str,
    details: SandboxCheckoutRequest,
    _: None = Depends(require_internal_token),
    conn: Any = Depends(get_connection),
) -> dict[str, Any]:
    """Create a server-priced PayHere recurring checkout intent."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant_id):
        raise HTTPException(status_code=400, detail="Invalid tenant")
    if details.plan_code not in SANDBOX_PLANS:
        raise HTTPException(status_code=400, detail="Choose starter or growth")
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", details.email):
        raise HTTPException(status_code=400, detail="Valid email required")
    if not re.fullmatch(r"[+0-9 ()-]{7,20}", details.phone):
        raise HTTPException(status_code=400, detail="Valid phone required")
    try:
        merchant_id, secret, notify_url, return_url, cancel_url = merchant_settings()
        amount = plan_amount(details.plan_code)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    linked = conn.execute(
        "SELECT billing_account_id FROM billing_account_tenants WHERE tenant_id = %s", (tenant_id,),
    ).fetchone()
    if linked:
        raise HTTPException(status_code=409, detail="Checkout belongs to the company account")
    existing = conn.execute(
        "SELECT status FROM tenant_entitlements WHERE tenant_id = %s", (tenant_id,),
    ).fetchone()
    if existing and existing["status"] == "active":
        raise HTTPException(status_code=409, detail="An active package already exists")
    order_id = "ph_" + uuid.uuid4().hex
    conn.execute(
        "INSERT INTO payhere_checkout_orders (order_id, tenant_id, plan_code, amount, currency) "
        "VALUES (%s, %s, %s, %s, 'LKR')",
        (order_id, tenant_id, details.plan_code, amount),
    )
    fields = {
        "merchant_id": merchant_id,
        "return_url": return_url,
        "cancel_url": cancel_url,
        "notify_url": notify_url,
        "order_id": order_id,
        "items": f"AI-POD {details.plan_code.title()} sandbox subscription",
        "currency": "LKR",
        "amount": amount,
        "recurrence": "1 Month",
        "duration": "Forever",
        "first_name": details.first_name,
        "last_name": details.last_name,
        "email": details.email,
        "phone": details.phone,
        "address": details.address,
        "city": details.city,
        "country": details.country,
        "hash": checkout_hash(merchant_id, order_id, amount, "LKR", secret),
    }
    return {"checkout_url": SANDBOX_CHECKOUT_URL, "fields": fields, "order_id": order_id}


@app.post("/v1/payhere/notify", include_in_schema=False)
async def payhere_notification(request: Request, conn: Any = Depends(get_connection)) -> dict[str, str]:
    """Only a verified, matching, first authorization activates a package."""
    body = await request.body()
    if len(body) > 16_384:
        raise HTTPException(status_code=413, detail="Notification too large")
    if "application/x-www-form-urlencoded" not in request.headers.get("content-type", ""):
        raise HTTPException(status_code=415, detail="Expected form notification")
    parsed = parse_qs(body.decode("utf-8"), keep_blank_values=True)
    fields = {key: values[0] for key, values in parsed.items() if values}
    try:
        merchant_id, secret, *_ = merchant_settings()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="PayHere is not configured") from exc
    if not valid_notification(fields, merchant_id, secret):
        raise HTTPException(status_code=401, detail="Invalid payment notification")
    with conn.transaction():
        order = conn.execute(
            "SELECT tenant_id, plan_code, amount, currency, status, subscription_id "
            "FROM payhere_checkout_orders WHERE order_id = %s FOR UPDATE",
            (fields["order_id"],),
        ).fetchone()
        if not order:
            raise HTTPException(status_code=404, detail="Checkout order not found")
        if (fields["payhere_amount"] != f"{order['amount']:.2f}"
                or fields["payhere_currency"] != order["currency"]):
            raise HTTPException(status_code=409, detail="Payment amount or currency mismatch")
        message_type = fields.get("message_type", "")
        payment_id = fields.get("payment_id", "")
        subscription_id = fields.get("subscription_id", "")
        event_key = hashlib.sha256(
            "|".join((fields["order_id"], payment_id, message_type,
                      fields["status_code"])).encode("utf-8")
        ).hexdigest()
        inserted = conn.execute(
            "INSERT INTO payhere_notifications (event_key, order_id, payment_id, message_type, status_code) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (event_key) DO NOTHING RETURNING event_key",
            (event_key, fields["order_id"], payment_id, message_type, fields["status_code"]),
        ).fetchone()
        if not inserted:
            return {"status": "duplicate"}
        if fields["status_code"] == "2" and message_type == "AUTHORIZATION_SUCCESS":
            if not payment_id or not subscription_id:
                raise HTTPException(status_code=409, detail="Missing PayHere payment identifiers")
            if order["status"] == "paid":
                return {"status": "already_paid"}
            _, _, included_personalized, included_events, rpm = SANDBOX_PLANS[order["plan_code"]]
            today = datetime.now(timezone.utc).date()
            conn.execute(
                "INSERT INTO tenant_entitlements (tenant_id, plan_code, status, period_start, period_end, "
                "included_personalized, included_events, rate_limit_rpm, allow_overage) "
                "VALUES (%s, %s, 'active', %s, %s, %s, %s, %s, FALSE) "
                "ON CONFLICT (tenant_id) DO UPDATE SET plan_code = EXCLUDED.plan_code, "
                "status = 'active', period_start = EXCLUDED.period_start, "
                "period_end = EXCLUDED.period_end, included_personalized = EXCLUDED.included_personalized, "
                "included_events = EXCLUDED.included_events, rate_limit_rpm = EXCLUDED.rate_limit_rpm, "
                "revision = tenant_entitlements.revision + 1, updated_at = NOW()",
                (order["tenant_id"], order["plan_code"], today, today + timedelta(days=30),
                 included_personalized, included_events, rpm),
            )
            conn.execute(
                "UPDATE payhere_checkout_orders SET status = 'paid', subscription_id = %s, "
                "updated_at = NOW() WHERE order_id = %s",
                (subscription_id, fields["order_id"]),
            )
            return {"status": "activated"}
        if fields["status_code"] == "-3" and order["status"] == "paid":
            conn.execute(
                "UPDATE tenant_entitlements SET status = 'suspended', revision = revision + 1, "
                "updated_at = NOW() WHERE tenant_id = %s",
                (order["tenant_id"],),
            )
            conn.execute(
                "UPDATE payhere_checkout_orders SET status = 'chargeback', updated_at = NOW() "
                "WHERE order_id = %s", (fields["order_id"],),
            )
            return {"status": "suspended"}
        if fields["status_code"] in {"-1", "-2", "-3"} and order["status"] == "pending":
            conn.execute(
                "UPDATE payhere_checkout_orders SET status = 'failed', updated_at = NOW() WHERE order_id = %s",
                (fields["order_id"],),
            )
        # Sandbox sends an accelerated recurring installment. Record it without
        # advancing a real billing period or creating a second paid grant.
        return {"status": "recorded"}
