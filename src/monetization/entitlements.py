"""Read signed billing entitlements for owner visibility and shadow decisions.

The engine never connects to the billing database. This module does not
enforce quotas; observed usage can lag while SQS messages are in flight.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import time
from urllib.parse import urlparse
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any

import requests

logger = logging.getLogger(__name__)
_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_LOCK = Lock()
_GRACE_SECONDS = 600


def clear_entitlement_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def activate_trial_entitlement(tenant_id: str, package_preference: str) -> dict[str, Any]:
    """Request an idempotent trial grant from the private billing service."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant_id):
        raise ValueError("Invalid tenant ID")
    if package_preference not in {"starter", "growth"}:
        raise ValueError("Choose starter or growth")
    base_url = os.environ.get("BILLING_API_URL", "").rstrip("/")
    token = os.environ.get("BILLING_INTERNAL_TOKEN", "")
    secret = os.environ.get("BILLING_SIGNING_SECRET", "")
    if not base_url or len(token) < 32 or len(secret) < 32:
        raise RuntimeError("Billing service is not configured")
    response = requests.post(
        f"{base_url}/v1/internal/tenants/{tenant_id}/trial",
        headers={"X-Internal-Token": token},
        json={"package_preference": package_preference}, timeout=3.0,
    )
    response.raise_for_status()
    payload = _verified_payload(response.json(), tenant_id, secret)
    if payload.get("plan_code") != "trial" or not payload.get("trial_grant_id"):
        raise ValueError("Billing service returned an invalid trial grant")
    with _CACHE_LOCK:
        _CACHE[tenant_id] = (time.monotonic() + 60, payload)
    return payload


def get_paddle_catalog() -> dict[str, Any]:
    """Read public checkout metadata from the private billing service."""
    base_url = os.environ.get("BILLING_API_URL", "").rstrip("/")
    token = os.environ.get("BILLING_INTERNAL_TOKEN", "")
    if not base_url or len(token) < 32:
        raise RuntimeError("Billing service is not configured")
    response = requests.get(
        f"{base_url}/v1/internal/paddle/catalog",
        headers={"X-Internal-Token": token}, timeout=5.0,
    )
    response.raise_for_status()
    document = response.json()
    if (document.get("environment") != "sandbox"
            or not str(document.get("client_token", "")).startswith("test_")
            or not isinstance(document.get("tiers"), list)):
        raise ValueError("Invalid Paddle catalog response")
    return document


def create_paddle_portal_session(tenant_id: str, action: str = "overview") -> str:
    """Ask billing to mint a portal URL for the authenticated account owner."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant_id):
        raise ValueError("Invalid tenant ID")
    base_url = os.environ.get("BILLING_API_URL", "").rstrip("/")
    token = os.environ.get("BILLING_INTERNAL_TOKEN", "")
    if not base_url or len(token) < 32:
        raise RuntimeError("Billing service is not configured")
    response = requests.post(
        f"{base_url}/v1/internal/tenants/{tenant_id}/paddle/portal-session",
        headers={"X-Internal-Token": token}, timeout=12.0,
        params={"action": action},
    )
    response.raise_for_status()
    url = response.json().get("url", "")
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".paddle.com"):
        raise ValueError("Invalid Paddle customer portal URL")
    return url


def create_paddle_checkout(tenant_id: str, plan_code: str, interval: str = "month") -> dict[str, Any]:
    """Ask the private billing service for an owner-bound sandbox checkout intent."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant_id):
        raise ValueError("Invalid tenant ID")
    base_url = os.environ.get("BILLING_API_URL", "").rstrip("/")
    token = os.environ.get("BILLING_INTERNAL_TOKEN", "")
    if not base_url or len(token) < 32:
        raise RuntimeError("Billing service is not configured")
    response = requests.post(
        f"{base_url}/v1/internal/tenants/{tenant_id}/paddle/checkout",
        headers={"X-Internal-Token": token},
        json={"plan_code": plan_code, "interval": interval}, timeout=5.0,
    )
    response.raise_for_status()
    document = response.json()
    if (document.get("environment") != "sandbox"
            or not isinstance(document.get("intent_id"), str)
            or not str(document.get("client_token", "")).startswith("test_")
            or not str(document.get("price_id", "")).startswith("pri_")
            or not str(document.get("transaction_id", "")).startswith("txn_")):
        raise ValueError("Invalid Paddle checkout response")
    return document


def request_paddle_plan_change(tenant_id: str, plan_code: str, *, preview: bool, interval: str | None = None) -> dict[str, Any]:
    """Forward an owner-bound plan change to the private sandbox billing service."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant_id):
        raise ValueError("Invalid tenant ID")
    if plan_code not in {"starter", "growth", "scale"}:
        raise ValueError("Choose a valid plan")
    if interval is not None and interval not in {"month", "year"}:
        raise ValueError("Choose a valid billing interval")
    base_url = os.environ.get("BILLING_API_URL", "").rstrip("/")
    token = os.environ.get("BILLING_INTERNAL_TOKEN", "")
    if not base_url or len(token) < 32:
        raise RuntimeError("Billing service is not configured")
    suffix = "/preview" if preview else ""
    response = requests.post(
        f"{base_url}/v1/internal/tenants/{tenant_id}/paddle/plan-change{suffix}",
        headers={"X-Internal-Token": token}, json={"plan_code": plan_code, "interval": interval}, timeout=30.0,
    )
    response.raise_for_status()
    document = response.json()
    if (document.get("plan_code") != plan_code
            or document.get("kind") not in {"upgrade", "downgrade", "interval_change"}
            or (interval is not None and document.get("interval") != interval)):
        raise ValueError("Billing service returned an invalid plan change")
    if not preview:
        clear_entitlement_cache()
    return document


def link_business_entitlement(owner_id: str, tenant_id: str) -> None:
    """Require a registered owner package before adding a business tenant."""
    for value in (owner_id, tenant_id):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
            raise ValueError("Invalid tenant ID")
    base_url = os.environ.get("BILLING_API_URL", "").rstrip("/")
    token = os.environ.get("BILLING_INTERNAL_TOKEN", "")
    if not base_url or len(token) < 32:
        raise RuntimeError("Billing service is not configured")
    response = requests.post(
        f"{base_url}/v1/internal/tenants/{tenant_id}/billing-account",
        headers={"X-Internal-Token": token}, json={"billing_account_id": owner_id}, timeout=3.0,
    )
    response.raise_for_status()
    document = response.json()
    if document.get("tenant_id") != tenant_id or document.get("billing_account_id") != owner_id:
        raise ValueError("Billing service returned an invalid business linkage")


def shadow_is_configured() -> bool:
    return os.environ.get("BILLING_SHADOW_ENTITLEMENTS", "").lower() in {"1", "true", "yes"}


def _verified_payload(document: dict[str, Any], tenant_id: str, secret: str) -> dict[str, Any]:
    payload = document.get("payload")
    signature = document.get("signature")
    if not isinstance(payload, dict) or not isinstance(signature, str):
        raise ValueError("Malformed entitlement response")
    message = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    expected = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise ValueError("Invalid entitlement signature")
    if payload.get("schema_version") != 1 or payload.get("tenant_id") != tenant_id:
        raise ValueError("Wrong entitlement tenant or version")
    now = datetime.now(timezone.utc)
    expiry = datetime.fromisoformat(str(payload["expires_at"]).replace("Z", "+00:00"))
    if expiry.tzinfo is None or expiry <= now or expiry > now + timedelta(seconds=120):
        raise ValueError("Expired or implausible entitlement")
    if payload.get("status") not in {"trialing", "active", "past_due", "suspended"}:
        raise ValueError("Invalid entitlement status")
    return payload


def get_entitlement(tenant_id: str, *, refresh: bool = False) -> dict[str, Any] | None:
    """Return a verified snapshot, or a bounded last-known copy on outage."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant_id):
        return None
    base_url = os.environ.get("BILLING_API_URL", "").rstrip("/")
    token = os.environ.get("BILLING_INTERNAL_TOKEN", "")
    secret = os.environ.get("BILLING_SIGNING_SECRET", "")
    if not base_url or len(token) < 32 or len(secret) < 32:
        return None
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _CACHE.get(tenant_id)
    if cached and cached[0] > now and not refresh:
        return cached[1]
    try:
        response = requests.get(
            f"{base_url}/v1/internal/tenants/{tenant_id}/entitlements",
            headers={"X-Internal-Token": token},
            timeout=1.0,
        )
        response.raise_for_status()
        payload = _verified_payload(response.json(), tenant_id, secret)
        with _CACHE_LOCK:
            _CACHE[tenant_id] = (now + 60, payload)
        return payload
    except Exception:
        logger.warning("Could not refresh entitlement for tenant %s", tenant_id, exc_info=True)
        if cached and cached[0] + _GRACE_SECONDS > now:
            return {**cached[1], "stale": True}
        return None


def log_shadow_decision(tenant_id: str, metric: str) -> None:
    """Observe a possible quota decision after the response; never enforce it."""
    snapshot = get_entitlement(tenant_id)
    if not snapshot:
        return
    usage = snapshot.get("usage", {})
    if metric == "recommendation_personalized":
        consumed = int(usage.get(metric, 0))
        limit = int(snapshot["included_personalized"])
    elif metric == "tracked_event":
        consumed = int(usage.get(metric, 0))
        limit = int(snapshot["included_events"])
    else:
        return
    logger.info(
        "Billing shadow decision: tenant=%s metric=%s observed=%s limit=%s would_exceed=%s",
        tenant_id, metric, consumed, limit, consumed >= limit,
    )
