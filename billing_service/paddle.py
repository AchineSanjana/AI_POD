"""Paddle Sandbox checkout configuration and webhook signature verification."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import time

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


def verify_signature(body: bytes, header: str, secret: str, *, now: int | None = None) -> bool:
    if not secret or not header:
        return False
    fields: dict[str, list[str]] = {}
    for part in header.split(";"):
        key, sep, value = part.strip().partition("=")
        if sep:
            fields.setdefault(key, []).append(value)
    try:
        timestamp = int(fields["ts"][0])
        signatures = fields["h1"]
    except (KeyError, ValueError, IndexError):
        return False
    if abs((now or int(time.time())) - timestamp) > 30:
        return False
    expected = hmac.new(secret.encode(), str(timestamp).encode() + b":" + body, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, signature) for signature in signatures)
