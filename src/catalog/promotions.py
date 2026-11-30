"""Validate catalog offer fields and expose only currently valid promotions."""

from __future__ import annotations

import math
from collections import Counter
from datetime import datetime, timezone
from typing import Any

OFFER_FIELDS = ("offer_price", "offer_label", "offer_start_at", "offer_end_at")


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value)) or (
        isinstance(value, str) and not value.strip()
    )


def _date(value: Any, field: str) -> str | None:
    if _blank(value):
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an ISO 8601 timestamp with a timezone")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO 8601 timestamp with a timezone") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def normalize_offer_fields(data: dict[str, Any], price: float | None,
                           existing: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a validated full offer record for create, patch, or CSV import."""
    values = {field: (existing or {}).get(field) for field in OFFER_FIELDS}
    values.update({field: data[field] for field in OFFER_FIELDS if field in data})
    raw_offer_price = values["offer_price"]
    if _blank(raw_offer_price):
        if "offer_price" in data and any(not _blank(data.get(field)) for field in OFFER_FIELDS[1:] if field in data):
            raise ValueError("An offer price is required when setting offer details")
        if "offer_price" not in data and any(not _blank(values[field]) for field in OFFER_FIELDS[1:]):
            raise ValueError("An offer price is required when setting offer details")
        return dict.fromkeys(OFFER_FIELDS)
    try:
        offer_price = float(raw_offer_price)
    except (TypeError, ValueError) as exc:
        raise ValueError("offer_price must be a non-negative number") from exc
    if not math.isfinite(offer_price) or offer_price < 0:
        raise ValueError("offer_price must be a non-negative number")
    if price is None or not math.isfinite(float(price)) or price <= offer_price:
        raise ValueError("offer_price must be lower than the regular price")
    label = values["offer_label"]
    label = str(label).strip() if not _blank(label) else "Special offer"
    if len(label) > 80:
        raise ValueError("offer_label must be 80 characters or fewer")
    start = _date(values["offer_start_at"], "offer_start_at")
    end = _date(values["offer_end_at"], "offer_end_at")
    if start and end and end <= start:
        raise ValueError("offer_end_at must be after offer_start_at")
    return {"offer_price": offer_price, "offer_label": label,
            "offer_start_at": start, "offer_end_at": end}


def active_offer(product: dict[str, Any], now: datetime | None = None) -> dict[str, Any] | None:
    """Never advertise an expired, future, or invalid discount."""
    try:
        if str(product.get("status") or "active").strip().lower() != "active":
            return None
        stock = product.get("in_stock")
        if stock is not None and not _blank(stock) and float(stock) <= 0:
            return None
        fields = normalize_offer_fields(product, product.get("price"))
        offer_price = fields["offer_price"]
        if offer_price is None:
            return None
        current = now or datetime.now(timezone.utc)
        start = _date(fields["offer_start_at"], "offer_start_at")
        end = _date(fields["offer_end_at"], "offer_end_at")
        if (start and current < datetime.fromisoformat(start.replace("Z", "+00:00"))) or (
            end and current >= datetime.fromisoformat(end.replace("Z", "+00:00"))
        ):
            return None
        regular = float(product["price"])
        return {"label": fields["offer_label"], "regular_price": regular,
                "offer_price": offer_price,
                "discount_percent": round((regular - offer_price) / regular * 100),
                "ends_at": end}
    except (TypeError, ValueError, OverflowError):
        return None


def rank_offers(active_products: dict[str, dict[str, Any]],
                personalized_products: list[dict[str, Any]], top_n: int,
                now: datetime | None = None,
                customer_signals: dict[str, float] | None = None) -> list[dict[str, Any]]:
    """Rank valid offers using model order, customer activity, and category variety."""
    candidates = []
    rank = {str(item["product_id"]): index for index, item in enumerate(personalized_products)}
    signals = customer_signals or {}
    recent_product_id = getattr(customer_signals, "recent_product_id", None)
    recent_at = getattr(customer_signals, "recent_at", None)
    current = now or datetime.now(timezone.utc)
    categories: Counter[str] = Counter()
    brands: Counter[str] = Counter()
    for index, item in enumerate(personalized_products[:30]):
        product = active_products.get(str(item["product_id"]), {})
        weight = 1.0 / (index + 1)
        if product.get("category"):
            categories[str(product["category"]).casefold()] += weight
        if product.get("brand"):
            brands[str(product["brand"]).casefold()] += weight
    for product_id, weight in signals.items():
        product = active_products.get(product_id, {})
        if product.get("category"):
            categories[str(product["category"]).casefold()] += weight
        if product.get("brand"):
            brands[str(product["brand"]).casefold()] += weight
    for product_id, product in active_products.items():
        offer = active_offer(product, now=now)
        if not offer:
            continue
        category = str(product.get("category") or "").casefold()
        brand = str(product.get("brand") or "").casefold()
        score = (
            (24.0 / (rank[product_id] + 1) if product_id in rank else 0.0)
            + 30.0 * math.log1p(max(0.0, signals.get(product_id, 0.0)))
            + 3.0 * math.log1p(max(0.0, categories[category]))
            + 1.5 * math.log1p(max(0.0, brands[brand]))
            + offer["discount_percent"] * 0.02
        )
        if product_id == recent_product_id and recent_at is not None:
            age_days = max(0.0, (current - recent_at).total_seconds() / 86400.0)
            score += 110.0 * (0.5 ** (age_days / 2.0))
        candidates.append((score, product_id, product, offer))
    candidates.sort(key=lambda item: (-item[0], item[1]))

    # Keep one broad category from filling the whole storefront when alternatives exist.
    chosen = []
    category_counts: Counter[str] = Counter()
    for candidate in candidates:
        category = str(candidate[2].get("category") or "General").casefold()
        if category_counts[category] < 2:
            chosen.append(candidate)
            category_counts[category] += 1
        if len(chosen) >= top_n:
            break
    if len(chosen) < top_n:
        chosen_ids = {candidate[1] for candidate in chosen}
        chosen.extend(candidate for candidate in candidates if candidate[1] not in chosen_ids)
    return [
        {"rank": index, "product_id": pid, "product_name": product.get("product_name"),
         "category": product.get("category"), "price": product.get("price"),
         "image_url": product.get("image_url"), "product_url": product.get("product_url"),
         "offer": offer}
        for index, (_, pid, product, offer) in enumerate(chosen[:top_n], start=1)
    ]
