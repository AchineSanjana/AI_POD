"""Read a customer's historical and recent activity for offer ranking."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import io
import json
import logging
import math

from src.storage.base_storage import StorageBackend
from src.telemetry.collector import _BUFFER, _BUFFER_LOCK

logger = logging.getLogger(__name__)

EVENT_WEIGHTS = {"view": 1.0, "click": 3.0, "add_to_cart": 5.0, "purchase": 8.0}
MAX_TELEMETRY_FILES = 300


class OfferSignals(dict[str, float]):
    """Product preferences plus the customer's most recent high-intent action."""

    recent_product_id: str | None = None
    recent_at: datetime | None = None


def _recent_weight(record: dict, now: datetime) -> float:
    event_type = str(record.get("event_type") or "").strip().lower()
    base = EVENT_WEIGHTS.get(event_type, 0.0)
    if not base:
        return 0.0
    try:
        occurred = datetime.fromisoformat(str(record.get("ts") or "").replace("Z", "+00:00"))
        age_days = max(0.0, (now - occurred.astimezone(timezone.utc)).total_seconds() / 86400)
    except (ValueError, TypeError):
        age_days = 30.0
    return base * 4.0 * (0.5 ** (age_days / 14.0))


def customer_offer_signals(
    tenant_id: str, customer_id: str, storage: StorageBackend,
    now: datetime | None = None,
) -> OfferSignals:
    """Combine saved training interactions with recent tracked customer events.

    The processed CSV is the historical source. The latest telemetry parts and the
    in-memory buffer supply events that have not reached the next model training run.
    The part-file limit bounds request work for large tenants.
    """
    current = now or datetime.now(timezone.utc)
    scores: OfferSignals = OfferSignals()
    path = f"data/processed/{tenant_id}/interactions.csv"
    if storage.exists(path):
        try:
            reader = csv.DictReader(io.StringIO(storage.read_file(path).decode("utf-8-sig")))
            for row in reader:
                if str(row.get("customer_id") or "").strip() != customer_id:
                    continue
                product_id = str(row.get("product_id") or "").strip()
                if not product_id:
                    continue
                try:
                    weight = float(row.get("weight") or EVENT_WEIGHTS.get(str(row.get("event_type") or "").lower(), 1.0))
                except (TypeError, ValueError):
                    weight = 1.0
                if math.isfinite(weight) and weight > 0:
                    scores[product_id] = scores.get(product_id, 0.0) + min(weight, 20.0)
        except (OSError, UnicodeError, csv.Error) as exc:
            logger.warning("Could not read offer history for %s: %s", tenant_id, exc)

    def add_event(record: dict) -> None:
        if (record.get("type") != "event" or record.get("request_source") == "test"
                or str(record.get("customer_id") or "").strip() != customer_id):
            return
        product_id = str(record.get("product_id") or "").strip()
        if product_id:
            scores[product_id] = scores.get(product_id, 0.0) + _recent_weight(record, current)
            if str(record.get("event_type") or "").lower() in {"click", "add_to_cart", "purchase"}:
                try:
                    occurred = datetime.fromisoformat(str(record.get("ts") or "").replace("Z", "+00:00"))
                    occurred = occurred.astimezone(timezone.utc)
                except (ValueError, TypeError):
                    return
                if occurred <= current and (scores.recent_at is None or occurred > scores.recent_at):
                    scores.recent_product_id = product_id
                    scores.recent_at = occurred

    with _BUFFER_LOCK:
        pending = [record.copy() for record in _BUFFER if record.get("tenant_id") == tenant_id]
    for record in pending:
        add_event(record)

    try:
        parts = [path for path in storage.list_files(f"data/telemetry/{tenant_id}/")
                 if path.endswith(".jsonl")]
        for part in sorted(parts)[-MAX_TELEMETRY_FILES:]:
            for line in storage.read_file(part).splitlines():
                try:
                    add_event(json.loads(line))
                except (ValueError, TypeError):
                    continue
    except (OSError, UnicodeError) as exc:
        logger.warning("Could not read recent offer events for %s: %s", tenant_id, exc)
    return scores
