"""Optional serving gate based on a signed tenant entitlement."""

from __future__ import annotations

import os
from datetime import datetime, timezone

from src.monetization.entitlements import get_entitlement


def access_enforcement_enabled() -> bool:
    return (
        os.environ.get("BILLING_ACCESS_ENFORCEMENT", "").lower() in {"1", "true", "yes"}
        or os.environ.get("MONETIZATION_KEY_GATING", "").lower() in {"1", "true", "yes"}
    )


def personalization_allowed(tenant_id: str) -> bool:
    """Fail to popularity fallback when opted in and no valid package is active."""
    if not access_enforcement_enabled():
        return True
    entitlement = get_entitlement(tenant_id)
    if not entitlement or entitlement.get("status") not in {"trialing", "active"}:
        return False
    if entitlement.get("plan_code") == "trial":
        try:
            expires = datetime.fromisoformat(str(entitlement["trial_expires_at"]).replace("Z", "+00:00"))
        except (KeyError, TypeError, ValueError):
            return False
        return expires.tzinfo is not None and datetime.now(timezone.utc) < expires
    try:
        # Billing periods use an exclusive UTC date boundary.
        start = datetime.fromisoformat(str(entitlement["period_start"])).date()
        end = datetime.fromisoformat(str(entitlement["period_end"])).date()
    except (KeyError, TypeError, ValueError):
        return False
    today = datetime.now(timezone.utc).date()
    return start <= today < end
