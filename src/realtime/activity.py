"""Short-lived per-tenant shopper activity for immediate re-ranking.

Local development uses bounded process memory. Deployed replicas must use the
same DynamoDB table; no process-local history is used in production.
"""

from __future__ import annotations

import logging
import os
import time
from functools import lru_cache
from threading import Lock
from typing import Any
from uuid import uuid4

logger = logging.getLogger(__name__)
MAX_EVENTS = 20
MAX_LOCAL_SUBJECTS = 10_000
TTL_SECONDS = 7 * 24 * 3600
_MEMORY: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
_LOCK = Lock()


def _deployed() -> bool:
    return (os.environ.get("AI_POD_ENV", "").lower() == "production"
            or os.environ.get("STORAGE_BACKEND", "").lower() == "s3")


def activity_enabled() -> bool:
    setting = os.environ.get("REALTIME_PERSONALIZATION_ENABLED")
    return setting.lower() in {"1", "true", "yes"} if setting and setting.strip() else not _deployed()


def _backend() -> str:
    if not activity_enabled():
        return "disabled"
    if _deployed():
        return "dynamodb" if os.environ.get("REALTIME_ACTIVITY_TABLE") else "disabled"
    return os.environ.get("REALTIME_ACTIVITY_BACKEND", "memory").lower()


def clear_memory_activity() -> None:
    """Clear local activity; primarily for deterministic tests."""
    with _LOCK:
        _MEMORY.clear()


@lru_cache(maxsize=8)
def _dynamo_table(table_name: str, region: str):
    import boto3
    return boto3.resource("dynamodb", region_name=region).Table(table_name)


def _table():
    name = os.environ.get("REALTIME_ACTIVITY_TABLE", "")
    if not name:
        raise RuntimeError("REALTIME_ACTIVITY_TABLE is required")
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1"
    return _dynamo_table(name, region)


def _subjects(tenant_id: str, session_id: str | None, customer_id: str | None) -> list[tuple[str, str, str]]:
    subjects = []
    for kind, value in (("session", session_id), ("customer", customer_id)):
        if isinstance(value, str) and 0 < len(value.strip()) <= 128:
            subjects.append((tenant_id, kind, value.strip()))
    return subjects


def record_activity(event: dict[str, Any]) -> bool:
    """Store a validated tracking event before the API responds."""
    backend = _backend()
    if backend == "disabled":
        return False
    tenant_id = str(event["tenant_id"])
    subjects = _subjects(tenant_id, event.get("session_id"), event.get("customer_id"))
    if not subjects:
        return False
    now = int(time.time())
    record = {
        "event_id": uuid4().hex,
        "event_type": str(event["event_type"]),
        "product_id": str(event["product_id"]),
        "occurred_at_epoch": now,
        "expires_at_epoch": now + TTL_SECONDS,
    }
    try:
        if backend == "memory":
            with _LOCK:
                for subject in subjects:
                    if subject not in _MEMORY and len(_MEMORY) >= MAX_LOCAL_SUBJECTS:
                        _MEMORY.pop(next(iter(_MEMORY)))
                    events = _MEMORY.setdefault(subject, [])
                    events[:] = [item for item in events if int(item["expires_at_epoch"]) > now]
                    events.insert(0, record)
                    del events[MAX_EVENTS:]
            return True
        if backend == "dynamodb":
            table = _table()
            sort_key = f"{time.time_ns():020d}#{record['event_id']}"
            for tenant, kind, identity in subjects:
                table.put_item(Item={
                    "subject": f"{tenant}#{kind}#{identity}",
                    "event_key": sort_key,
                    **record,
                })
            return True
        logger.error("Unsupported realtime activity backend: %s", backend)
    except Exception:
        logger.exception("Could not store recent activity for tenant %s", tenant_id)
    return False


def recent_activity(tenant_id: str, session_id: str | None, customer_id: str | None) -> list[dict[str, Any]]:
    """Return newest unique events for this tenant and shopper/session."""
    backend = _backend()
    subjects = _subjects(tenant_id, session_id, customer_id)
    if backend == "disabled" or not subjects:
        return []
    now = int(time.time())
    events: list[dict[str, Any]] = []
    try:
        if backend == "memory":
            with _LOCK:
                for subject in subjects:
                    events.extend(_MEMORY.get(subject, []))
        elif backend == "dynamodb":
            from boto3.dynamodb.conditions import Key
            table = _table()
            for tenant, kind, identity in subjects:
                result = table.query(
                    KeyConditionExpression=Key("subject").eq(f"{tenant}#{kind}#{identity}"),
                    ScanIndexForward=False,
                    ConsistentRead=True,
                    Limit=MAX_EVENTS,
                )
                events.extend(result.get("Items", []))
        else:
            return []
    except Exception:
        logger.exception("Could not read recent activity for tenant %s", tenant_id)
        return []
    unique: dict[str, dict[str, Any]] = {}
    for event in events:
        if int(event.get("expires_at_epoch", 0)) > now:
            unique[str(event["event_id"])] = event
    return sorted(unique.values(), key=lambda value: int(value["occurred_at_epoch"]), reverse=True)[:MAX_EVENTS]
