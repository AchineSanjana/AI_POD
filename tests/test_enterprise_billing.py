"""Enterprise price creation and webhook provisioning without Paddle test litter."""

import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from pydantic import ValidationError

from billing_service import fulfillment, paddle
from billing_service.app import EnterpriseOffer


PRODUCT = "pro_" + "a" * 26
PRICE = "pri_" + "b" * 26
SUBSCRIPTION = "sub_" + "c" * 26


class Response:
    def __init__(self, status_code, data):
        self.status_code = status_code
        self._data = data

    def json(self):
        return self._data


class Result:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class Connection:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.calls = []

    def execute(self, sql, args):
        self.calls.append((sql, args))
        if sql.startswith("SELECT"):
            return Result(next(self.rows))
        return Result(None)


class EnterpriseBillingTests(unittest.TestCase):
    def test_quote_capacity_must_exceed_advanced(self):
        base = {"amount_minor": 25000, "interval": "month",
                "included_personalized": 5_000_001, "included_events": 50_000_001,
                "rate_limit_rpm": 3001}
        self.assertEqual(EnterpriseOffer(**base).rate_limit_rpm, 3001)
        for key, advanced_limit in (("included_personalized", 5_000_000),
                                    ("included_events", 50_000_000),
                                    ("rate_limit_rpm", 3000)):
            with self.subTest(key=key), self.assertRaises(ValidationError):
                EnterpriseOffer(**{**base, key: advanced_limit})

    def test_custom_price_uses_sandbox_and_exact_minor_amount(self):
        request_id = uuid.uuid4()
        with patch.dict(os.environ, {
            "PADDLE_ENV": "sandbox", "PADDLE_SANDBOX_API_KEY": "pdl_sdbx_apikey_test",
            "PADDLE_SANDBOX_ENTERPRISE_PRODUCT_ID": PRODUCT,
        }), patch.object(paddle.requests, "post", return_value=Response(201, {
            "data": {"id": PRICE, "product_id": PRODUCT}
        })) as post:
            self.assertEqual(paddle.create_enterprise_price(request_id, 25000, "month"), (PRICE, PRODUCT))
            args, kwargs = post.call_args
            self.assertEqual(args[0], "https://sandbox-api.paddle.com/prices")
            self.assertEqual(kwargs["json"]["unit_price"], {"amount": "25000", "currency_code": "USD"})
            self.assertEqual(kwargs["json"]["type"], "custom")
            self.assertEqual(kwargs["json"]["quantity"], {"minimum": 1, "maximum": 1})

    def test_upgrade_requires_explicit_billing_mode(self):
        with patch.dict(os.environ, {
            "PADDLE_ENV": "sandbox", "PADDLE_SANDBOX_API_KEY": "pdl_sdbx_apikey_test",
        }), patch.object(paddle.requests, "get") as get:
            with self.assertRaisesRegex(ValueError, "billing mode"):
                paddle.apply_enterprise_price(SUBSCRIPTION, PRICE, "")
            get.assert_not_called()

    def test_upgrade_replaces_existing_item_without_charging(self):
        current = Response(200, {"data": {"status": "active", "items": [
            {"price": {"id": "pri_" + "d" * 26}}
        ]}})
        updated = Response(200, {"data": {"id": SUBSCRIPTION, "items": [
            {"price": {"id": PRICE}}
        ]}})
        with patch.dict(os.environ, {
            "PADDLE_ENV": "sandbox", "PADDLE_SANDBOX_API_KEY": "pdl_sdbx_apikey_test",
        }), patch.object(paddle.requests, "get", return_value=current), \
             patch.object(paddle.requests, "patch", return_value=updated) as patch_request:
            self.assertEqual(paddle.apply_enterprise_price(SUBSCRIPTION, PRICE, "do_not_bill"), "applied")
            body = patch_request.call_args.kwargs["json"]
            self.assertEqual(body, {"items": [{"price_id": PRICE, "quantity": 1}],
                                    "proration_billing_mode": "do_not_bill"})

    def test_verified_enterprise_subscription_grants_quoted_limits(self):
        now = datetime.now(timezone.utc)
        request_id = uuid.uuid4()
        conn = Connection([
            {"tenant_id": "company", "plan_code": "starter", "checkout_price_id": "pri_" + "d" * 26,
             "current_price_id": PRICE, "status": "active", "period_start": now,
             "period_end": now + timedelta(days=30)},
            {"exists": 1},
            {"request_id": request_id, "included_personalized": 10_000_000,
             "included_events": 100_000_000, "rate_limit_rpm": 5000},
        ])
        self.assertTrue(fulfillment._provision_if_ready(conn, SUBSCRIPTION))
        entitlement = next(args for sql, args in conn.calls if sql.startswith("INSERT INTO tenant_entitlements"))
        self.assertEqual(entitlement[1:3], ("enterprise", "active"))
        self.assertEqual(entitlement[5:8], (10_000_000, 100_000_000, 5000))
        self.assertTrue(any(sql.startswith("UPDATE enterprise_requests SET status = 'accepted'")
                            for sql, _ in conn.calls))

    def test_canceled_enterprise_subscription_suspends_access(self):
        now = datetime.now(timezone.utc)
        conn = Connection([
            {"tenant_id": "company", "plan_code": "enterprise", "checkout_price_id": PRICE,
             "current_price_id": PRICE, "status": "canceled", "period_start": now,
             "period_end": now + timedelta(days=30)},
            {"exists": 1},
            {"request_id": uuid.uuid4(), "included_personalized": 100,
             "included_events": 1000, "rate_limit_rpm": 20},
        ])
        self.assertTrue(fulfillment._provision_if_ready(conn, SUBSCRIPTION))
        entitlement = next(args for sql, args in conn.calls if sql.startswith("INSERT INTO tenant_entitlements"))
        self.assertEqual(entitlement[1:3], ("enterprise", "suspended"))


if __name__ == "__main__":
    unittest.main()
