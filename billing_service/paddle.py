"""Paddle Sandbox checkout configuration and webhook signature verification."""

from __future__ import annotations

import os
import re
from types import SimpleNamespace
from urllib.parse import urlparse
from uuid import UUID

import requests

from paddle_billing import Client, Environment, Options
from paddle_billing.Notifications import Secret, Verifier
from paddle_billing.Resources.CustomerPortalSessions.Operations.CreateCustomerPortalSession import CreateCustomerPortalSession

PLAN_LIMITS = {
    "starter": (100_000, 1_000_000, 120),
    "growth": (1_000_000, 10_000_000, 600),
    "scale": (5_000_000, 50_000_000, 3_000),
}

TIERS = (
    {"code": "starter", "name": "Starter", "description": "For a first recommendation integration.",
     "features": ["One business workspace", "100,000 personalized responses", "Standard onboarding"]},
    {"code": "growth", "name": "Pro", "description": "For growing catalogs and traffic.",
     "features": ["1,000,000 personalized responses", "Higher API rate limit", "More room for event tracking"]},
    {"code": "scale", "name": "Advanced", "description": "For larger integrations.",
     "features": ["5,000,000 personalized responses", "Higher API rate limit", "Capacity review before launch"]},
)


def catalog_config() -> dict[str, object]:
    """Return public sandbox checkout metadata; fail if any required setting is absent."""
    if os.environ.get("PADDLE_ENV") != "sandbox":
        raise ValueError("Set PADDLE_ENV=sandbox before using Paddle checkout")
    token = os.environ.get("PADDLE_SANDBOX_CLIENT_TOKEN", "").strip()
    if not token.startswith("test_"):
        raise ValueError("Paddle sandbox client token is not configured")
    tiers = []
    for tier in TIERS:
        code = tier["code"]
        price_ids = {}
        for interval in ("month", "year"):
            price_id = os.environ.get(f"PADDLE_SANDBOX_{code.upper()}_{interval.upper()}_PRICE_ID", "").strip()
            if not re.fullmatch(r"pri_[a-z0-9]{26}", price_id):
                raise ValueError(f"Paddle sandbox {code} {interval} price ID is not configured")
            price_ids[interval] = price_id
        tiers.append({**tier, "priceId": price_ids})
    all_price_ids = [price_id for tier in tiers for price_id in tier["priceId"].values()]
    if len(set(all_price_ids)) != len(all_price_ids):
        raise ValueError("Paddle sandbox price IDs must be unique across packages and billing intervals")
    return {"environment": "sandbox", "client_token": token, "tiers": tiers}


def checkout_config(plan_code: str, interval: str = "month") -> tuple[str, str]:
    if plan_code not in PLAN_LIMITS or interval not in {"month", "year"}:
        raise ValueError("Choose a valid package and billing interval")
    catalog = catalog_config()
    tier = next(tier for tier in catalog["tiers"] if tier["code"] == plan_code)
    return catalog["client_token"], tier["priceId"][interval]


def verify_signature(body: bytes, header: str, secret: str) -> bool:
    """Verify the unmodified webhook bytes with Paddle's official Python SDK."""
    if not secret or not header:
        return False
    try:
        request = SimpleNamespace(body=body, headers={"Paddle-Signature": header})
        return bool(Verifier(30).verify(request, Secret(secret)))
    except (ValueError, TypeError, KeyError, IndexError):
        return False


def create_portal_session_url(customer_id: str, subscription_ids: list[str]) -> str:
    """Mint a fresh Paddle-hosted URL using a server-only sandbox API key."""
    if os.environ.get("PADDLE_ENV") != "sandbox":
        raise ValueError("Set PADDLE_ENV=sandbox before creating a customer portal session")
    key = os.environ.get("PADDLE_SANDBOX_API_KEY", "").strip()
    if not key.startswith("pdl_sdbx_apikey_"):
        raise ValueError("Paddle sandbox API key is not configured")
    client = Client(key, options=Options(Environment.SANDBOX), timeout=10.0, retry_count=1)
    session = client.customer_portal_sessions.create(
        customer_id, CreateCustomerPortalSession(subscription_ids=subscription_ids),
    )
    url = session.urls.general.overview
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".paddle.com"):
        raise ValueError("Paddle returned an invalid customer portal URL")
    return url


def create_enterprise_price(
    request_id: UUID, amount_minor: int, interval: str,
) -> tuple[str, str]:
    """Create one customer-specific recurring sandbox price for an approved quote."""
    if os.environ.get("PADDLE_ENV") != "sandbox":
        raise ValueError("Enterprise quotes require Paddle sandbox")
    key = os.environ.get("PADDLE_SANDBOX_API_KEY", "").strip()
    product_id = os.environ.get("PADDLE_SANDBOX_ENTERPRISE_PRODUCT_ID", "").strip()
    if not key.startswith("pdl_sdbx_apikey_") or not re.fullmatch(r"pro_[a-z0-9]{26}", product_id):
        raise ValueError("Enterprise Paddle product and sandbox API key must be configured")
    if interval not in {"month", "year"} or not 100 <= amount_minor <= 100_000_000:
        raise ValueError("Invalid Enterprise amount or billing interval")
    payload = {
        "description": f"AI-POD Enterprise quote {request_id}",
        "name": f"Enterprise {'monthly' if interval == 'month' else 'yearly'} agreement",
        "type": "custom",
        "product_id": product_id,
        "billing_cycle": {"interval": interval, "frequency": 1},
        "unit_price": {"amount": str(amount_minor), "currency_code": "USD"},
        "quantity": {"minimum": 1, "maximum": 1},
        "custom_data": {"enterprise_request_id": str(request_id)},
    }
    response = requests.post(
        "https://sandbox-api.paddle.com/prices",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=payload, timeout=15,
    )
    if response.status_code != 201:
        code = response.json().get("error", {}).get("code", "unknown")
        raise ValueError(f"Paddle could not create the Enterprise quote price ({code})")
    data = response.json().get("data", {})
    price_id = data.get("id", "")
    if not re.fullmatch(r"pri_[a-z0-9]{26}", price_id) or data.get("product_id") != product_id:
        raise ValueError("Paddle returned an invalid Enterprise price")
    return price_id, product_id


def apply_enterprise_price(subscription_id: str, price_id: str, billing_mode: str) -> str:
    """Replace one sandbox subscription item after an operator agrees billing terms."""
    if os.environ.get("PADDLE_ENV") != "sandbox":
        raise ValueError("Enterprise upgrades require Paddle sandbox")
    key = os.environ.get("PADDLE_SANDBOX_API_KEY", "").strip()
    if not key.startswith("pdl_sdbx_apikey_"):
        raise ValueError("Paddle sandbox API key is not configured")
    if billing_mode not in {"do_not_bill", "prorated_immediately", "prorated_next_billing_period",
                            "full_immediately", "full_next_billing_period"}:
        raise ValueError("Choose a valid Paddle billing mode")
    url = f"https://sandbox-api.paddle.com/subscriptions/{subscription_id}"
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    current = requests.get(url, headers=headers, timeout=15)
    if current.status_code != 200:
        raise ValueError(f"Paddle subscription lookup failed ({current.status_code})")
    data = current.json().get("data", {})
    if data.get("status") not in {"active", "trialing"} or len(data.get("items", [])) != 1:
        raise ValueError("Paddle subscription is not an active single-plan subscription")
    if data["items"][0].get("price", {}).get("id") == price_id:
        return "already_applied"
    response = requests.patch(url, headers=headers, timeout=30, json={
        "items": [{"price_id": price_id, "quantity": 1}],
        "proration_billing_mode": billing_mode,
    })
    if response.status_code != 200:
        code = response.json().get("error", {}).get("code", "unknown")
        raise ValueError(f"Paddle subscription upgrade failed ({code})")
    updated = response.json().get("data", {})
    if updated.get("id") != subscription_id or updated.get("items", [{}])[0].get("price", {}).get("id") != price_id:
        raise ValueError("Paddle returned an unexpected subscription price")
    return "applied"
