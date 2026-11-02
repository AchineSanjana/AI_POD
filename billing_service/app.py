"""Billing entitlements and Paddle sandbox checkout API.

Internal routes require a service token. The public payment route accepts
Paddle's signed server notifications. Sandbox checkout never charges a real card.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

from billing_service.fulfillment import dispatch_verified_event, parse_verified_event
from billing_service.paddle import (
    apply_enterprise_price, catalog_config, checkout_config, create_enterprise_price, create_portal_session_url,
    verify_signature,
)

app = FastAPI(title="AI-POD Billing Read API", docs_url=None, redoc_url=None, openapi_url=None)
logger = logging.getLogger(__name__)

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


class EnterpriseRequest(BaseModel):
    company_name: str = Field(min_length=1, max_length=200)
    contact_email: str = Field(min_length=3, max_length=254)
    requirements: str = Field(min_length=10, max_length=3000)


class EnterpriseOffer(BaseModel):
    amount_minor: int = Field(ge=100, le=100_000_000)
    interval: str
    included_personalized: int = Field(gt=5_000_000, le=10_000_000_000)
    included_events: int = Field(gt=50_000_000, le=100_000_000_000)
    rate_limit_rpm: int = Field(gt=3_000, le=100_000)


class EnterpriseCheckoutRequest(BaseModel):
    request_id: uuid.UUID


class EnterpriseUpgradeRequest(BaseModel):
    proration_billing_mode: str


def require_internal_token(x_internal_token: str | None = Header(None)) -> None:
    expected = os.environ.get("BILLING_INTERNAL_TOKEN", "")
    if len(expected) < 32:
        raise HTTPException(status_code=503, detail="Billing service is not configured")
    if not x_internal_token or not hmac.compare_digest(x_internal_token, expected):
        raise HTTPException(status_code=401, detail="Invalid internal token")


def require_operator_token(x_operator_token: str | None = Header(None)) -> None:
    expected = os.environ.get("BILLING_OPERATOR_TOKEN", "")
    if len(expected) < 32:
        raise HTTPException(status_code=503, detail="Enterprise operator access is not configured")
    if not x_operator_token or not hmac.compare_digest(x_operator_token, expected):
        raise HTTPException(status_code=401, detail="Invalid operator token")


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


@app.post("/v1/internal/tenants/{tenant_id}/paddle/portal-session")
def create_paddle_portal_session(
    tenant_id: str,
    _: None = Depends(require_internal_token),
    conn: Any = Depends(get_connection),
) -> dict[str, str]:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant_id):
        raise HTTPException(status_code=400, detail="Invalid tenant")
    rows = conn.execute(
        "SELECT s.customer_id, s.subscription_id FROM paddle_checkout_intents AS i "
        "JOIN paddle_subscriptions AS s ON s.subscription_id = i.subscription_id "
        "JOIN paddle_customers AS c ON c.customer_id = s.customer_id "
        "WHERE i.tenant_id = %s AND i.status IN ('paid', 'trialing') "
        "ORDER BY i.updated_at DESC LIMIT 20",
        (tenant_id,),
    ).fetchall()
    if not rows:
        raise HTTPException(
            status_code=409,
            detail="This company has no Paddle subscription. Complete checkout with this account first.",
        )
    customer_id = rows[0]["customer_id"]
    subscription_ids = [row["subscription_id"] for row in rows if row["customer_id"] == customer_id]
    try:
        url = create_portal_session_url(customer_id, subscription_ids)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("Could not mint Paddle portal session for tenant %s: %s", tenant_id, type(exc).__name__)
        raise HTTPException(status_code=502, detail="Paddle customer portal is unavailable") from exc
    return {"url": url}


@contextmanager
def webhook_connection():
    """Open the database only after raw-body signature verification succeeds."""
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


@app.post("/v1/internal/tenants/{tenant_id}/enterprise/requests")
def request_enterprise(
    tenant_id: str,
    details: EnterpriseRequest,
    _: None = Depends(require_internal_token),
    conn: Any = Depends(get_connection),
) -> dict[str, str]:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant_id):
        raise HTTPException(status_code=400, detail="Invalid tenant")
    if conn.execute("SELECT 1 FROM billing_account_tenants WHERE tenant_id = %s", (tenant_id,)).fetchone():
        raise HTTPException(status_code=409, detail="Enterprise requests belong to the company account")
    existing = conn.execute(
        "SELECT request_id, status FROM enterprise_requests WHERE tenant_id = %s "
        "AND (status = 'requested' OR (status = 'offered' AND expires_at > NOW())) "
        "ORDER BY created_at DESC LIMIT 1",
        (tenant_id,),
    ).fetchone()
    if existing:
        return {"request_id": str(existing["request_id"]), "status": existing["status"]}
    request_id = uuid.uuid4()
    conn.execute(
        "INSERT INTO enterprise_requests "
        "(request_id, tenant_id, company_name, contact_email, requirements, status) "
        "VALUES (%s, %s, %s, %s, %s, 'requested')",
        (request_id, tenant_id, details.company_name.strip(),
         details.contact_email.strip().lower(), details.requirements.strip()),
    )
    return {"request_id": str(request_id), "status": "requested"}


@app.get("/v1/internal/tenants/{tenant_id}/enterprise/requests/latest")
def latest_enterprise_request(
    tenant_id: str,
    _: None = Depends(require_internal_token),
    conn: Any = Depends(get_connection),
) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant_id):
        raise HTTPException(status_code=400, detail="Invalid tenant")
    row = conn.execute(
        "SELECT request_id, status, price_id, billing_interval, "
        "included_personalized, included_events, rate_limit_rpm, expires_at "
        "FROM enterprise_requests WHERE tenant_id = %s ORDER BY created_at DESC LIMIT 1",
        (tenant_id,),
    ).fetchone()
    if not row:
        return {"status": "none"}
    if row["status"] == "offered" and row["expires_at"] <= datetime.now(timezone.utc):
        return {"status": "expired", "request_id": str(row["request_id"])}
    active_subscription = conn.execute(
        "SELECT 1 FROM paddle_subscriptions WHERE tenant_id = %s "
        "AND status IN ('active', 'trialing') LIMIT 1", (tenant_id,),
    ).fetchone()
    return {
        "request_id": str(row["request_id"]), "status": row["status"],
        "price_id": row["price_id"], "interval": row["billing_interval"],
        "included_personalized": row["included_personalized"],
        "included_events": row["included_events"],
        "rate_limit_rpm": row["rate_limit_rpm"],
        "expires_at": row["expires_at"].isoformat() if row["expires_at"] else None,
        "requires_operator_upgrade": bool(active_subscription),
    }


@app.post("/v1/internal/enterprise/requests/{request_id}/offer")
def offer_enterprise(
    request_id: uuid.UUID,
    offer: EnterpriseOffer,
    _: None = Depends(require_operator_token),
    conn: Any = Depends(get_connection),
) -> dict[str, str]:
    if offer.interval not in {"month", "year"}:
        raise HTTPException(status_code=400, detail="Choose month or year")
    row = conn.execute(
        "SELECT tenant_id, status, price_id FROM enterprise_requests WHERE request_id = %s FOR UPDATE",
        (request_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Enterprise request not found")
    if row["status"] == "offered":
        return {"request_id": str(request_id), "status": "offered", "price_id": row["price_id"]}
    if row["status"] != "requested":
        raise HTTPException(status_code=409, detail="This request cannot receive a new quote")
    try:
        price_id, product_id = create_enterprise_price(request_id, offer.amount_minor, offer.interval)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("Enterprise quote price creation failed: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="Paddle Enterprise price creation failed; inspect Paddle before retrying") from exc
    conn.execute(
        "UPDATE enterprise_requests SET status = 'offered', price_id = %s, product_id = %s, "
        "amount_minor = %s, currency_code = 'USD', billing_interval = %s, "
        "included_personalized = %s, included_events = %s, rate_limit_rpm = %s, "
        "expires_at = NOW() + INTERVAL '30 days', updated_at = NOW() "
        "WHERE request_id = %s",
        (price_id, product_id, str(offer.amount_minor), offer.interval,
         offer.included_personalized, offer.included_events, offer.rate_limit_rpm, request_id),
    )
    return {"request_id": str(request_id), "status": "offered", "price_id": price_id}


@app.post("/v1/internal/tenants/{tenant_id}/enterprise/checkout")
def enterprise_checkout(
    tenant_id: str,
    details: EnterpriseCheckoutRequest,
    _: None = Depends(require_internal_token),
    conn: Any = Depends(get_connection),
) -> dict[str, str]:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant_id):
        raise HTTPException(status_code=400, detail="Invalid tenant")
    row = conn.execute(
        "SELECT price_id FROM enterprise_requests WHERE request_id = %s AND tenant_id = %s "
        "AND status = 'offered' AND expires_at > NOW()",
        (details.request_id, tenant_id),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=409, detail="No current Enterprise quote belongs to this company")
    active = conn.execute(
        "SELECT 1 FROM paddle_subscriptions WHERE tenant_id = %s AND status IN ('active', 'trialing') LIMIT 1",
        (tenant_id,),
    ).fetchone()
    if active:
        raise HTTPException(status_code=409, detail="An active subscription needs a managed plan change")
    token = catalog_config()["client_token"]
    intent_id = uuid.uuid4()
    conn.execute(
        "INSERT INTO paddle_checkout_intents (intent_id, tenant_id, plan_code, price_id) "
        "VALUES (%s, %s, 'enterprise', %s)",
        (intent_id, tenant_id, row["price_id"]),
    )
    return {"intent_id": str(intent_id), "client_token": token,
            "price_id": row["price_id"], "environment": "sandbox"}


@app.post("/v1/internal/enterprise/requests/{request_id}/apply-upgrade")
def apply_enterprise_upgrade(
    request_id: uuid.UUID,
    details: EnterpriseUpgradeRequest,
    _: None = Depends(require_operator_token),
    conn: Any = Depends(get_connection),
) -> dict[str, str]:
    quote = conn.execute(
        "SELECT tenant_id, price_id FROM enterprise_requests "
        "WHERE request_id = %s AND status IN ('offered', 'accepted') AND expires_at > NOW()",
        (request_id,),
    ).fetchone()
    if not quote:
        raise HTTPException(status_code=409, detail="Current Enterprise quote not found")
    subscriptions = conn.execute(
        "SELECT subscription_id FROM paddle_subscriptions WHERE tenant_id = %s "
        "AND status IN ('active', 'trialing') ORDER BY updated_at DESC LIMIT 2",
        (quote["tenant_id"],),
    ).fetchall()
    if len(subscriptions) != 1:
        raise HTTPException(status_code=409, detail="Exactly one active subscription is required")
    subscription_id = subscriptions[0]["subscription_id"]
    try:
        result = apply_enterprise_price(
            subscription_id, quote["price_id"], details.proration_billing_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("Enterprise subscription update failed: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="Paddle Enterprise update failed; inspect Paddle before retrying") from exc
    return {"request_id": str(request_id), "subscription_id": subscription_id, "status": result}


@app.post("/v1/paddle/webhook", include_in_schema=False)
async def paddle_webhook(request: Request) -> dict[str, str]:
    # Read the original bytes and verify with Paddle's SDK before parsing or opening the DB.
    body = await request.body()
    if len(body) > 256_000:
        raise HTTPException(status_code=413, detail="Webhook too large")
    secret = os.environ.get("PADDLE_SANDBOX_WEBHOOK_SECRET", "")
    if not verify_signature(body, request.headers.get("paddle-signature", ""), secret):
        raise HTTPException(status_code=401, detail="Invalid Paddle signature")
    event = parse_verified_event(body)
    with webhook_connection() as conn:
        with conn.transaction():
            inserted = conn.execute(
                "INSERT INTO paddle_webhook_events (event_id, event_type, occurred_at) VALUES (%s, %s, %s) "
                "ON CONFLICT (event_id) DO NOTHING RETURNING event_id",
                (event.event_id, event.event_type, event.occurred_at),
            ).fetchone()
            if not inserted:
                return {"status": "duplicate"}
            return {"status": dispatch_verified_event(conn, event)}
