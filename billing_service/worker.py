"""Consume AI-POD billing usage records from SQS into PostgreSQL.

The unique event ledger and daily increment execute in one transaction, so
duplicate SQS delivery cannot inflate a tenant's daily usage.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

logger = logging.getLogger(__name__)
TENANT_RE = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
METRICS = frozenset({
    "recommendation_personalized",
    "recommendation_fallback",
    "recommendation_empty",
    "tracked_event",
})


def parse_usage_event(body: str) -> dict[str, Any]:
    """Accept only the versioned, PII-free engine event contract."""
    data = json.loads(body)
    if not isinstance(data, dict) or set(data) != {
        "schema_version", "event_id", "tenant_id", "metric", "count", "occurred_at"
    }:
        raise ValueError("Invalid usage event fields")
    if data["schema_version"] != 1 or type(data["count"]) is not int or data["count"] != 1:
        raise ValueError("Unsupported usage event version or count")
    if not isinstance(data["tenant_id"], str) or not TENANT_RE.fullmatch(data["tenant_id"]):
        raise ValueError("Invalid tenant_id")
    if data["metric"] not in METRICS:
        raise ValueError("Invalid metric")
    event_id = UUID(str(data["event_id"]))
    occurred_at = datetime.fromisoformat(str(data["occurred_at"]).replace("Z", "+00:00"))
    if occurred_at.tzinfo is None:
        raise ValueError("occurred_at must have a timezone")
    return {
        "event_id": event_id,
        "tenant_id": data["tenant_id"],
        "metric": data["metric"],
        "occurred_at": occurred_at.astimezone(timezone.utc),
    }


def process_usage_event(conn: Any, body: str) -> bool:
    """Insert a new event and its daily increment atomically.

    Returns True for a new event and False for a duplicate. Invalid messages
    raise and remain on SQS until the configured dead-letter policy handles them.
    """
    event = parse_usage_event(body)
    with conn.transaction():
        inserted = conn.execute(
            """INSERT INTO usage_events (event_id, tenant_id, metric, occurred_at)
               VALUES (%s, %s, %s, %s)
               ON CONFLICT (event_id) DO NOTHING RETURNING event_id""",
            (event["event_id"], event["tenant_id"], event["metric"], event["occurred_at"]),
        ).fetchone()
        if inserted is None:
            return False
        conn.execute(
            """INSERT INTO daily_usage (tenant_id, usage_date, metric, total)
               VALUES (%s, %s, %s, 1)
               ON CONFLICT (tenant_id, usage_date, metric)
               DO UPDATE SET total = daily_usage.total + EXCLUDED.total""",
            (event["tenant_id"], event["occurred_at"].date(), event["metric"]),
        )
    return True


def poll_once(sqs: Any, conn: Any, queue_url: str) -> tuple[int, int]:
    """Process at most ten messages; acknowledge only after a DB commit."""
    messages = sqs.receive_message(
        QueueUrl=queue_url,
        MaxNumberOfMessages=10,
        WaitTimeSeconds=10,
    ).get("Messages", [])
    received = len(messages)
    inserted = 0
    for message in messages:
        try:
            is_new = process_usage_event(conn, message["Body"])
            sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=message["ReceiptHandle"])
            inserted += int(is_new)
        except Exception:
            logger.exception("Usage message was not committed; leaving it on SQS for retry")
    return received, inserted


def main() -> None:
    import boto3
    import psycopg

    logging.basicConfig(level=logging.INFO)
    queue_url = os.environ.get("BILLING_USAGE_QUEUE_URL", "").strip()
    dsn = os.environ.get("BILLING_DATABASE_URL", "").strip()
    if not queue_url or not dsn:
        raise SystemExit("BILLING_USAGE_QUEUE_URL and BILLING_DATABASE_URL are required")
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1"
    sqs = boto3.client("sqs", region_name=region)
    while True:
        try:
            # Autocommit makes each conn.transaction() commit before its SQS ack.
            # Without it, the connection's outer transaction would commit only
            # after the whole batch, after messages had already been deleted.
            with psycopg.connect(dsn, autocommit=True) as conn:
                received, inserted = poll_once(sqs, conn, queue_url)
            if received:
                logger.info("Processed %s usage messages; %s new", received, inserted)
        except Exception:
            logger.exception("Billing worker poll failed; retrying")
            time.sleep(5)


if __name__ == "__main__":
    main()
