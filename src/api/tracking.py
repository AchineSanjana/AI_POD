"""Client-side tracking API endpoint for real-time interaction and conversion events.

Authenticated strictly by public API keys ('pk-...'). Pushes validated events onto
an in-memory ingestion queue (stubbed for Step 19) and returns 202 Accepted.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request

from src.api.auth import get_public_key_tenant
from src.api.rate_limiter import check_rate_limit
from src.api.schemas import TrackEventAcceptedResponse
from src.queue.tracking_queue import get_sqs_config, push_tracking_event_to_sqs
from src.monetization.usage import TRACKED_EVENT, emit_usage_event, queue_is_configured
from src.monetization.entitlements import log_shadow_decision, shadow_is_configured
from src.monetization.access import personalization_allowed
from src.realtime.activity import clear_memory_activity, record_activity

router = APIRouter(
    prefix="/track",
    tags=["tracking"],
    dependencies=[Depends(check_rate_limit(scope="tracking"))],
)

# ---------------------------------------------------------------------------
# Step 19 Queue Stub: In-memory event buffer
# ---------------------------------------------------------------------------
EVENT_QUEUE: list[dict[str, Any]] = []


def push_event(event: dict[str, Any]) -> None:
    """Push an event record onto the ingestion queue."""
    EVENT_QUEUE.append(event)


def get_queued_events(tenant_id: str | None = None) -> list[dict[str, Any]]:
    """Retrieve queued events, optionally filtered by tenant_id."""
    if tenant_id is None:
        return list(EVENT_QUEUE)
    return [e for e in EVENT_QUEUE if e.get("tenant_id") == tenant_id]


def clear_queue() -> None:
    """Clear all events in the queue stub (useful for test isolation)."""
    EVENT_QUEUE.clear()
    clear_memory_activity()


# ---------------------------------------------------------------------------
# POST /v1/track Endpoint
# ---------------------------------------------------------------------------


@router.post(
    "",
    status_code=202,
    response_model=TrackEventAcceptedResponse,
    summary="Track client interaction event",
    description="Record a client interaction event. Authenticated strictly by public API keys.",
)
async def track_event(
    request: Request,
    background_tasks: BackgroundTasks,
    tenant_id: str = Depends(get_public_key_tenant),
) -> dict[str, str]:
    """Ingest a single client interaction event.

    - Authenticated by a public key only.
    - Validates payload shape, rejecting malformed events with 400.
    - Resolves tenant from public key (never from body).
    - Pushes event onto queue (Step 19 stub).
    - Returns minimal 202 Accepted response.
    """
    if os.environ.get("MONETIZATION_KEY_GATING", "").lower() in {"1", "true", "yes"}:
        if not personalization_allowed(tenant_id):
            raise HTTPException(status_code=403, detail="Company package is inactive or expired")

    # 1. Parse JSON body
    try:
        raw_body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Malformed JSON in request body")

    if not isinstance(raw_body, dict):
        raise HTTPException(status_code=400, detail="Request body must be a JSON object")

    # 2. Validate payload shape
    event_type = raw_body.get("event_type")
    if event_type not in {"view", "click", "add_to_cart", "purchase"}:
        raise HTTPException(
            status_code=400,
            detail="Invalid 'event_type': must be one of 'view', 'click', 'add_to_cart', 'purchase'",
        )

    session_id = raw_body.get("session_id")
    if not isinstance(session_id, str) or not session_id.strip():
        raise HTTPException(
            status_code=400,
            detail="Missing or invalid 'session_id': non-empty string required",
        )

    product_id = raw_body.get("product_id")
    if not isinstance(product_id, str) or not product_id.strip():
        raise HTTPException(
            status_code=400,
            detail="Missing or invalid 'product_id': non-empty string required",
        )

    customer_id = raw_body.get("customer_id")
    if customer_id is not None and not isinstance(customer_id, str):
        raise HTTPException(
            status_code=400,
            detail="Invalid 'customer_id': must be string or null",
        )
    if isinstance(customer_id, str):
        customer_id = customer_id.strip() or None

    quantity = raw_body.get("quantity")
    if quantity is not None:
        if isinstance(quantity, bool) or not isinstance(quantity, (int, float)):
            raise HTTPException(
                status_code=400,
                detail="Invalid 'quantity': must be a number",
            )
        if quantity < 0:
            raise HTTPException(
                status_code=400,
                detail="Invalid 'quantity': cannot be negative",
            )

    ts = raw_body.get("timestamp")
    if ts is not None and not isinstance(ts, str):
        raise HTTPException(
            status_code=400,
            detail="Invalid 'timestamp': must be an ISO 8601 string",
        )
    if not ts or not str(ts).strip():
        timestamp = datetime.now(timezone.utc).isoformat()
    else:
        timestamp = str(ts).strip()

    # 3. Build event record: tenant_id strictly resolved from public key
    event_record = {
        "tenant_id": tenant_id,
        "event_type": event_type,
        "customer_id": customer_id,
        "session_id": session_id.strip(),
        "product_id": product_id.strip(),
        "quantity": quantity,
        "timestamp": timestamp,
    }

    # 4. Only report durable acceptance in production. Local demos can use the
    # in-memory buffer without SQS, but it is not a billable production ledger.
    durable_mode = (
        os.environ.get("AI_POD_ENV", "").lower() == "production"
        or os.environ.get("STORAGE_BACKEND", "").lower() == "s3"
    )
    configured_queue_url = get_sqs_config()[1]
    sent_to_sqs = push_tracking_event_to_sqs(event_record) if durable_mode or configured_queue_url else False
    if durable_mode and not sent_to_sqs:
        raise HTTPException(status_code=503, detail="Tracking queue unavailable; retry the event")
    if not durable_mode:
        push_event(event_record)
    record_activity(event_record)

    if queue_is_configured():
        background_tasks.add_task(emit_usage_event, tenant_id, TRACKED_EVENT)
    if shadow_is_configured():
        background_tasks.add_task(log_shadow_decision, tenant_id, TRACKED_EVENT)

    # 5. Return fast minimal 202 Accepted response
    return {"status": "accepted"}
