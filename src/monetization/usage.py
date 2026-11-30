"""Emit minimal billing usage records without affecting API responses.

This is shadow metering only. A failed send is logged and must be reconciled
before the resulting ledger is used to invoice or enforce quotas.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from uuid import uuid4

logger = logging.getLogger(__name__)

PERSONALIZED_RECOMMENDATION = "recommendation_personalized"
FALLBACK_RECOMMENDATION = "recommendation_fallback"
EMPTY_RECOMMENDATION = "recommendation_empty"
TRACKED_EVENT = "tracked_event"
ALLOWED_METRICS = frozenset({
    PERSONALIZED_RECOMMENDATION,
    FALLBACK_RECOMMENDATION,
    EMPTY_RECOMMENDATION,
    TRACKED_EVENT,
})


def recommendation_metric(recommendations: list, is_fallback: bool) -> str:
    """Separate saleable model results from operational fallback/empty traffic."""
    if not recommendations:
        return EMPTY_RECOMMENDATION
    return FALLBACK_RECOMMENDATION if is_fallback else PERSONALIZED_RECOMMENDATION


def queue_is_configured() -> bool:
    return bool(os.environ.get("BILLING_USAGE_QUEUE_URL", "").strip())


def emit_usage_event(tenant_id: str, metric: str) -> bool:
    """Send one PII-free event to the dedicated billing queue.

    Call from a FastAPI background task after a successful response. Returns
    False on delivery failure, leaving the API response unaffected.
    """
    queue_url = os.environ.get("BILLING_USAGE_QUEUE_URL", "").strip()
    if not queue_url:
        return False
    if metric not in ALLOWED_METRICS:
        raise ValueError(f"Unsupported usage metric: {metric}")
    if not tenant_id or not tenant_id.strip():
        raise ValueError("tenant_id is required")

    event = {
        "schema_version": 1,
        "event_id": str(uuid4()),
        "tenant_id": tenant_id,
        "metric": metric,
        "count": 1,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        import boto3

        region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1"
        boto3.client("sqs", region_name=region).send_message(
            QueueUrl=queue_url,
            MessageBody=json.dumps(event, separators=(",", ":")),
        )
        return True
    except Exception:
        logger.exception("Billing usage emission failed for tenant %s, metric %s", tenant_id, metric)
        return False
