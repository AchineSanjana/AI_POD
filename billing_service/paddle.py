"""Paddle Sandbox checkout configuration and webhook signature verification."""

from __future__ import annotations

import os
import re
from types import SimpleNamespace
from urllib.parse import urlparse

from paddle_billing import Client, Environment, Options
from paddle_billing.Notifications import Secret, Verifier
from paddle_billing.Resources.CustomerPortalSessions.Operations.CreateCustomerPortalSession import CreateCustomerPortalSession
from paddle_billing.Resources.Transactions.Operations.CreateTransaction import CreateTransaction
from paddle_billing.Resources.Transactions.Operations.Create.TransactionCreateItem import TransactionCreateItem

PLAN_LIMITS = {
    "starter": (100_000, 1_000_000, 120),
    "growth": (1_000_000, 10_000_000, 600),
    "scale": (5_000_000, 50_000_000, 3_000),
}

TIERS = (
    {"code": "starter", "name": "Starter", "description": "For a first recommendation integration.",
     "features": ["7-day Paddle trial", "100,000 personalized responses per period",
                  "1,000,000 accepted events per period", "120 requests per minute"]},
    {"code": "growth", "name": "Pro", "description": "For growing catalogs and traffic.",
     "features": ["7-day Paddle trial", "1,000,000 personalized responses per period",
                  "10,000,000 accepted events per period", "600 requests per minute"]},
    {"code": "scale", "name": "Advanced", "description": "For larger integrations.",
     "features": ["7-day Paddle trial", "5,000,000 personalized responses per period",
                  "50,000,000 accepted events per period", "3,000 requests per minute"]},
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


def checkout_client() -> Client:
    if os.environ.get("PADDLE_ENV") != "sandbox":
        raise ValueError("Set PADDLE_ENV=sandbox before preparing checkout")
    key = os.environ.get("PADDLE_SANDBOX_API_KEY", "").strip()
    if not key.startswith("pdl_sdbx_apikey_"):
        raise ValueError("Paddle sandbox API key is not configured")
    return Client(key, options=Options(Environment.SANDBOX), timeout=12.0, retry_count=1)


def create_checkout_transaction(price_id: str, intent_id: str) -> str:
    """Create one draft transaction that can be reopened without a second charge."""
    transaction = checkout_client().transactions.create(CreateTransaction(
        items=[TransactionCreateItem(price_id=price_id, quantity=1)],
        custom_data={"intent_id": intent_id},
    ))
    if not re.fullmatch(r"txn_[a-z0-9]{26}", transaction.id):
        raise ValueError("Paddle returned an invalid transaction ID")
    return transaction.id


def checkout_transaction_status(transaction_id: str) -> str:
    status = checkout_client().transactions.get(transaction_id).status
    return str(getattr(status, "value", status))


def verify_signature(body: bytes, header: str, secret: str) -> bool:
    """Verify the unmodified webhook bytes with Paddle's official Python SDK."""
    if not secret or not header:
        return False
    try:
        request = SimpleNamespace(body=body, headers={"Paddle-Signature": header})
        return bool(Verifier(30).verify(request, Secret(secret)))
    except (ValueError, TypeError, KeyError, IndexError):
        return False


def create_portal_session_url(customer_id: str, subscription_ids: list[str], action: str = "overview") -> str:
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
    if action == "cancel":
        subscription = next((item for item in session.urls.subscriptions if item.id == subscription_ids[0]), None)
        if not subscription:
            raise ValueError("Paddle did not return a cancellation link")
        url = subscription.cancel_subscription
    elif action == "overview":
        url = session.urls.general.overview
    else:
        raise ValueError("Invalid customer portal action")
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".paddle.com"):
        raise ValueError("Paddle returned an invalid customer portal URL")
    return url
