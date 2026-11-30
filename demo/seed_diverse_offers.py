"""Add distinct sample offers to one local demo tenant without changing existing rows.

Usage: python demo/seed_diverse_offers.py TENANT_ID
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.catalog.service import add_product, list_products, update_product  # noqa: E402


DEMO_OFFERS = [
    ("demo-headphones", "Wireless headphones", "Audio", 5900, 4490),
    ("demo-router", "Home Wi-Fi router", "Networking", 7900, 6290),
    ("demo-backpack", "Everyday backpack", "Bags", 4500, 3500),
    ("demo-coffee-maker", "Compact coffee maker", "Kitchen", 12900, 9990),
    ("demo-fitness-band", "Fitness band", "Wearables", 9500, 7490),
    ("demo-smart-lamp", "Smart desk lamp", "Home", 3900, 2990),
    ("demo-power-bank", "Portable power bank", "Accessories", 4200, 3190),
    ("demo-book", "Travel guide book", "Books", 1800, 1390),
]

DEMO_DESCRIPTIONS = {
    "demo-headphones": "Comfortable wireless listening for calls, music, and travel.",
    "demo-router": "Reliable Wi-Fi coverage for devices around the home.",
    "demo-backpack": "A lightweight everyday bag for work and travel essentials.",
    "demo-coffee-maker": "A compact brewer for quick coffee at home or work.",
    "demo-fitness-band": "Keep track of daily activity while on the move.",
    "demo-smart-lamp": "Adjustable desk lighting for study and work.",
    "demo-power-bank": "Extra phone power when you are away from a charger.",
    "demo-book": "Practical ideas for planning your next trip.",
}

TELCO_ADDON_OFFERS = ("OnlineBackup", "OnlineSecurity", "DeviceProtection", "StreamingTV")


def main() -> None:
    if len(sys.argv) != 2 or not sys.argv[1].strip():
        raise SystemExit("Usage: python demo/seed_diverse_offers.py TENANT_ID")
    tenant_id = sys.argv[1].strip()
    catalog, _ = list_products(tenant_id, page_size=100)
    existing = {str(item["product_id"]): item for item in catalog["items"]}
    added = 0
    descriptions_updated = 0
    for product_id, name, category, price, offer_price in DEMO_OFFERS:
        if product_id in existing:
            if existing[product_id].get("description") == "Sample storefront product for testing personalized offers.":
                update_product(tenant_id, product_id, {"description": DEMO_DESCRIPTIONS[product_id]}, who="demo-offer-seed")
                descriptions_updated += 1
            continue
        add_product(tenant_id, {
            "product_id": product_id, "product_name": name, "category": category,
            "price": price, "offer_price": offer_price,
            "offer_label": "Demo special offer", "offer_start_at": "2026-01-01T00:00:00Z",
            "offer_end_at": "2030-01-01T00:00:00Z", "product_url": "/telco",
            "description": DEMO_DESCRIPTIONS[product_id],
        }, who="demo-offer-seed")
        added += 1
    updated = 0
    for product_id in TELCO_ADDON_OFFERS:
        product = existing.get(product_id)
        if not product or product.get("offer_price") is not None or product.get("offer"):
            continue
        regular = product.get("price")
        if regular is None or float(regular) <= 0:
            continue
        update_product(tenant_id, product_id, {
            "offer_price": round(float(regular) * 0.8, 2),
            "offer_label": "Demo service offer",
            "offer_start_at": "2026-01-01T00:00:00Z",
            "offer_end_at": "2030-01-01T00:00:00Z",
        }, who="demo-offer-seed")
        updated += 1
    print(f"Added {added} demo products and {updated} telco offers to {tenant_id}; refreshed {descriptions_updated} sample descriptions.")


if __name__ == "__main__":
    main()
