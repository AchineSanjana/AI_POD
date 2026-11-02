"""Immediate product/category re-ranking from recent shopper actions."""

from __future__ import annotations

from typing import Any

import pandas as pd

EVENT_WEIGHTS = {"view": 2.0, "click": 3.0, "add_to_cart": 4.0, "purchase": 1.0}


def rerank(
    base: list[dict[str, Any]],
    catalog: pd.DataFrame | None,
    activity: list[dict[str, Any]],
    top_n: int,
    context_product_id: str | None = None,
) -> list[dict[str, Any]]:
    """Promote recent interests and products related to the open detail page.

    The current detail-page product is omitted only from its related-items widget.
    General recommendations keep recently viewed products eligible.
    """
    if not activity and not context_product_id:
        return base[:top_n]
    candidates: dict[str, dict[str, Any]] = {}
    for item in base:
        pid = str(item.get("product_id", ""))
        if pid:
            candidates[pid] = dict(item)
    category_for: dict[str, str] = {}
    brand_for: dict[str, str] = {}
    if catalog is not None and not catalog.empty and "product_id" in catalog.columns:
        has_category = "category" in catalog.columns
        has_brand = "brand" in catalog.columns
        for row in catalog.itertuples(index=False):
            values = row._asdict()
            pid = str(values.get("product_id", ""))
            if not pid or pid == "nan":
                continue
            category = str(values.get("category", "")) if has_category else ""
            category_for[pid] = category if category != "nan" else ""
            brand = str(values.get("brand", "")) if has_brand else ""
            brand_for[pid] = brand if brand != "nan" else ""
            if pid not in candidates:
                name = values.get("product_name")
                candidates[pid] = {
                    "product_id": pid,
                    "product_name": None if pd.isna(name) else str(name),
                    "category": category_for[pid] or None,
                }
    direct_preferences: dict[str, float] = {}
    category_preferences: dict[str, float] = {}
    for index, event in enumerate(activity):
        product_id = str(event.get("product_id", ""))
        weight = EVENT_WEIGHTS.get(str(event.get("event_type")), 1.0) / (1 + index * .25)
        if product_id:
            direct_preferences[product_id] = min(6.0, direct_preferences.get(product_id, 0.0) + weight)
        category = category_for.get(product_id, "")
        if category:
            category_preferences[category] = min(3.0, category_preferences.get(category, 0.0) + weight * .35)
    scored = []
    context_category = category_for.get(context_product_id or "", "")
    context_brand = brand_for.get(context_product_id or "", "")
    for pid, item in candidates.items():
        if context_product_id and pid == context_product_id:
            continue
        original_rank = int(item.get("rank", 1000))
        base_score = 1.0 / (original_rank + 1) if original_rank < 1000 else 0.0
        category = category_for.get(pid) or str(item.get("category") or "")
        score = base_score + direct_preferences.get(pid, 0.0) + category_preferences.get(category, 0.0)
        if context_category and category == context_category:
            score += 3.0
        if context_brand and brand_for.get(pid) == context_brand:
            score += 1.0
        scored.append((score, -original_rank, pid, item))
    scored.sort(reverse=True)
    return [{"rank": index, "product_id": item["product_id"],
             "product_name": item.get("product_name"), "category": item.get("category")}
            for index, (_, _, _, item) in enumerate(scored[:top_n], 1)]
