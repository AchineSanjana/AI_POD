"""Server-only Paddle sandbox plan changes and their billing rules."""

from __future__ import annotations

import os
from decimal import Decimal
from typing import Any

from paddle_billing import Client, Environment, Options
from paddle_billing.Entities.Subscriptions.SubscriptionOnPaymentFailure import SubscriptionOnPaymentFailure
from paddle_billing.Entities.Subscriptions.SubscriptionProrationBillingMode import SubscriptionProrationBillingMode
from paddle_billing.Resources.Subscriptions.Operations.PreviewUpdateSubscription import PreviewUpdateSubscription
from paddle_billing.Resources.Subscriptions.Operations.Update.SubscriptionUpdateItem import SubscriptionUpdateItem
from paddle_billing.Resources.Subscriptions.Operations.UpdateSubscription import UpdateSubscription

from billing_service.paddle import catalog_config

PLAN_ORDER = {"starter": 0, "growth": 1, "scale": 2}
ZERO_DECIMAL_CURRENCIES = {"CLP", "JPY", "KRW", "VND"}


def target_price(plan_code: str, interval: str) -> str:
    if plan_code not in PLAN_ORDER or interval not in {"month", "year"}:
        raise ValueError("Choose a valid plan and billing interval")
    catalog = catalog_config()
    return next(tier["priceId"][interval] for tier in catalog["tiers"] if tier["code"] == plan_code)


def price_details(price_id: str) -> tuple[str, str]:
    for tier in catalog_config()["tiers"]:
        for interval, candidate in tier["priceId"].items():
            if candidate == price_id:
                return tier["code"], interval
    raise ValueError("Subscription price is not in the configured catalog")


def change_kind(current: str, target: str) -> str:
    if current not in PLAN_ORDER or target not in PLAN_ORDER:
        raise ValueError("Unknown plan")
    if PLAN_ORDER[target] > PLAN_ORDER[current]:
        return "upgrade"
    if PLAN_ORDER[target] < PLAN_ORDER[current]:
        return "downgrade"
    raise ValueError("Choose a different plan")


def billing_mode(kind: str, status: str) -> SubscriptionProrationBillingMode:
    if status not in {"active", "trialing"}:
        raise ValueError("Plan changes require an active or trialing subscription")
    if kind == "downgrade" or status == "trialing":
        return SubscriptionProrationBillingMode.DoNotBill
    if kind in {"upgrade", "interval_change"}:
        return SubscriptionProrationBillingMode.ProratedImmediately
    raise ValueError("Unknown plan change")


def _client() -> Client:
    if os.environ.get("PADDLE_ENV") != "sandbox":
        raise ValueError("Set PADDLE_ENV=sandbox before changing a subscription")
    key = os.environ.get("PADDLE_SANDBOX_API_KEY", "").strip()
    if not key.startswith("pdl_sdbx_apikey_"):
        raise ValueError("Paddle sandbox API key is not configured")
    return Client(key, options=Options(Environment.SANDBOX), timeout=20.0, retry_count=0)


def _operation(price_id: str, mode: SubscriptionProrationBillingMode, preview: bool):
    fields = {"items": [SubscriptionUpdateItem(price_id=price_id, quantity=1)],
              "proration_billing_mode": mode}
    if mode == SubscriptionProrationBillingMode.ProratedImmediately:
        fields["on_payment_failure"] = SubscriptionOnPaymentFailure.PreventChange
    return PreviewUpdateSubscription(**fields) if preview else UpdateSubscription(**fields)


def _money(minor: str, currency: str) -> str:
    code = str(currency)
    places = 0 if code in ZERO_DECIMAL_CURRENCIES else 2
    amount = Decimal(minor) / (Decimal(10) ** places)
    return f"{code} {amount:,.{places}f}"


def preview_change(subscription_id: str, price_id: str,
                   mode: SubscriptionProrationBillingMode) -> dict[str, Any]:
    result = _client().subscriptions.preview_update(subscription_id, _operation(price_id, mode, True))
    immediate = result.immediate_transaction
    next_tx = result.next_transaction
    return {
        "charge_now": _money(immediate.details.totals.grand_total, result.currency_code) if immediate else None,
        "next_payment": _money(next_tx.details.totals.grand_total, result.currency_code) if next_tx else None,
    }


def apply_change(subscription_id: str, price_id: str,
                 mode: SubscriptionProrationBillingMode) -> str:
    result = _client().subscriptions.update(subscription_id, _operation(price_id, mode, False))
    updated_price = result.items[0].price.id if result.items else None
    if updated_price != price_id:
        raise ValueError("Paddle returned a different subscription price")
    return result.status
