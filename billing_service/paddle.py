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
}


def checkout_config(plan_code: str) -> tuple[str, str]:
    if plan_code not in PLAN_LIMITS:
        raise ValueError("Choose starter or growth")
    token = os.environ.get("PADDLE_SANDBOX_CLIENT_TOKEN", "").strip()
    price_id = os.environ.get(f"PADDLE_SANDBOX_{plan_code.upper()}_PRICE_ID", "").strip()
    if not token.startswith("test_") or not re.fullmatch(r"pri_[a-z0-9]{26}", price_id):
        raise ValueError("Paddle sandbox client token or price ID is not configured")
    return token, price_id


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
