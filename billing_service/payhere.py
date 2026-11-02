"""PayHere hosted recurring checkout protocol, sandbox only.

PayHere specifies MD5 checksums for checkout and notifications. This module
uses them only as the provider's required wire format, with constant-time
comparison on callbacks. The merchant secret never reaches the browser.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from decimal import Decimal, InvalidOperation

SANDBOX_CHECKOUT_URL = "https://sandbox.payhere.lk/pay/checkout"
SANDBOX_PLANS = {
    "starter": ("PAYHERE_SANDBOX_STARTER_LKR", "100.00", 100_000, 1_000_000, 120),
    "growth": ("PAYHERE_SANDBOX_GROWTH_LKR", "200.00", 1_000_000, 10_000_000, 600),
}


def merchant_settings() -> tuple[str, str, str, str, str]:
    names = (
        "PAYHERE_SANDBOX_MERCHANT_ID", "PAYHERE_SANDBOX_MERCHANT_SECRET",
        "PAYHERE_NOTIFY_URL", "PAYHERE_RETURN_URL", "PAYHERE_CANCEL_URL",
    )
    values = tuple(os.environ.get(name, "").strip() for name in names)
    if not all(values):
        raise ValueError("PayHere sandbox merchant settings are incomplete")
    if not all(url.startswith("https://") for url in values[2:]):
        raise ValueError("PayHere callback and return URLs must use HTTPS")
    return values


def plan_amount(plan_code: str) -> str:
    if plan_code not in SANDBOX_PLANS:
        raise ValueError("Choose starter or growth")
    name, default, *_ = SANDBOX_PLANS[plan_code]
    try:
        amount = Decimal(os.environ.get(name, default)).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise ValueError("Invalid sandbox plan amount") from exc
    if amount <= 0:
        raise ValueError("Sandbox plan amount must be positive")
    return f"{amount:.2f}"


def _md5(value: str) -> str:
    return hashlib.md5(value.encode("utf-8")).hexdigest().upper()  # noqa: S324 - PayHere protocol


def checkout_hash(merchant_id: str, order_id: str, amount: str, currency: str, secret: str) -> str:
    return _md5(merchant_id + order_id + amount + currency + _md5(secret))


def notification_hash(fields: dict[str, str], secret: str) -> str:
    return _md5(
        fields["merchant_id"] + fields["order_id"] + fields["payhere_amount"]
        + fields["payhere_currency"] + fields["status_code"] + _md5(secret)
    )


def valid_notification(fields: dict[str, str], merchant_id: str, secret: str) -> bool:
    required = ("merchant_id", "order_id", "payhere_amount", "payhere_currency", "status_code", "md5sig")
    if any(not fields.get(name) for name in required) or fields["merchant_id"] != merchant_id:
        return False
    return hmac.compare_digest(notification_hash(fields, secret), fields["md5sig"].upper())
