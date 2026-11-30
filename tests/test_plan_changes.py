"""Owner-bound Paddle tier changes and deferred downgrade provisioning."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import billing_service.app as billing_app
from billing_service import fulfillment
from billing_service import plan_changes
from billing_service.plan_changes import billing_mode, change_kind
from paddle_billing.Entities.Subscriptions.SubscriptionProrationBillingMode import SubscriptionProrationBillingMode
from paddle_billing.Entities.Shared.CurrencyCode import CurrencyCode


class PlanConnection:
    def __init__(self, *, plan="scale", price="pri_scale", status="active"):
        self.current = {
            "plan_code": plan, "subscription_id": "sub_owned", "price_id": price,
            "status": status, "period_end": datetime.now(timezone.utc) + timedelta(days=14),
            "scheduled_change_action": None,
        }
        self.pending = None
        self.commits = 0
        self.sql = ""

    def execute(self, sql, params=None):
        self.sql = sql
        if "INSERT INTO paddle_plan_changes" in sql:
            self.pending = {"from_plan_code": params[2], "from_price_id": params[3],
                            "to_plan_code": params[4], "to_price_id": params[5],
                            "effective_at": params[6], "state": "preparing"}
        elif "SET state = 'pending'" in sql:
            self.pending["state"] = "pending"
        return self

    def fetchone(self):
        if "FROM billing_account_tenants" in self.sql:
            return None
        if "FROM tenant_entitlements AS e" in self.sql:
            return self.current
        if "FROM paddle_plan_changes" in self.sql:
            return self.pending
        return None

    def commit(self):
        self.commits += 1


def test_plan_rules_match_access_and_billing_expectations():
    assert change_kind("starter", "growth") == "upgrade"
    assert change_kind("scale", "starter") == "downgrade"
    assert billing_mode("upgrade", "active") == SubscriptionProrationBillingMode.ProratedImmediately
    assert billing_mode("upgrade", "trialing") == SubscriptionProrationBillingMode.DoNotBill
    assert billing_mode("interval_change", "active") == SubscriptionProrationBillingMode.ProratedImmediately
    assert billing_mode("interval_change", "trialing") == SubscriptionProrationBillingMode.DoNotBill
    assert billing_mode("downgrade", "active") == SubscriptionProrationBillingMode.DoNotBill
    with pytest.raises(ValueError):
        change_kind("starter", "starter")


def test_preview_uses_subscription_currency_for_next_transaction(monkeypatch):
    preview = SimpleNamespace(
        currency_code=CurrencyCode.USD, immediate_transaction=None,
        next_transaction=SimpleNamespace(
            details=SimpleNamespace(totals=SimpleNamespace(grand_total="1000")),
        ),
    )
    client = SimpleNamespace(subscriptions=SimpleNamespace(preview_update=lambda *_: preview))
    monkeypatch.setattr(plan_changes, "_client", lambda: client)
    result = plan_changes.preview_change(
        "sub_owned", "pri_target", SubscriptionProrationBillingMode.DoNotBill,
    )
    assert result == {"charge_now": None, "next_payment": "USD 10.00"}


def test_advanced_downgrade_is_guarded_before_paddle_update(monkeypatch):
    db = PlanConnection()
    monkeypatch.setattr(billing_app, "price_details", lambda price: ("scale", "month"))
    monkeypatch.setattr(billing_app, "target_price", lambda plan, interval: f"pri_{plan}")
    seen = []

    def apply(sub_id, price_id, mode):
        assert db.commits == 1
        assert db.pending["state"] == "preparing"
        seen.append((sub_id, price_id, mode))

    monkeypatch.setattr(billing_app, "apply_change", apply)
    result = billing_app.apply_paddle_plan_change(
        "owned_company", billing_app.PlanChangeRequest(plan_code="starter"), None, db,
    )
    assert result["kind"] == "downgrade"
    assert db.pending["state"] == "pending"
    assert db.pending["from_plan_code"] == "scale"
    assert seen == [("sub_owned", "pri_starter", SubscriptionProrationBillingMode.DoNotBill)]
    with pytest.raises(HTTPException) as error:
        billing_app.preview_paddle_plan_change(
            "owned_company", billing_app.PlanChangeRequest(plan_code="growth"), None, db,
        )
    assert error.value.status_code == 409


def test_starter_upgrade_uses_immediate_proration_and_no_downgrade_row(monkeypatch):
    db = PlanConnection(plan="starter", price="pri_starter")
    monkeypatch.setattr(billing_app, "price_details", lambda price: ("starter", "month"))
    monkeypatch.setattr(billing_app, "target_price", lambda plan, interval: f"pri_{plan}")
    seen = []
    monkeypatch.setattr(billing_app, "apply_change", lambda sub, price, mode: seen.append((price, mode)))
    result = billing_app.apply_paddle_plan_change(
        "owned_company", billing_app.PlanChangeRequest(plan_code="growth"), None, db,
    )
    assert result["kind"] == "upgrade"
    assert db.pending is None
    assert seen == [("pri_growth", SubscriptionProrationBillingMode.ProratedImmediately)]


@pytest.mark.parametrize("status, expected_mode", [
    ("active", SubscriptionProrationBillingMode.ProratedImmediately),
    ("trialing", SubscriptionProrationBillingMode.DoNotBill),
])
def test_same_tier_monthly_to_yearly_switches_existing_subscription(monkeypatch, status, expected_mode):
    db = PlanConnection(plan="starter", price="pri_starter_month", status=status)
    monkeypatch.setattr(billing_app, "price_details", lambda price: ("starter", "month"))
    monkeypatch.setattr(billing_app, "target_price", lambda plan, interval: f"pri_{plan}_{interval}")
    seen = []
    monkeypatch.setattr(billing_app, "apply_change", lambda sub, price, mode: seen.append((sub, price, mode)))
    selection = billing_app.PlanChangeRequest(plan_code="starter", interval="year")
    result = billing_app.apply_paddle_plan_change("owned_company", selection, None, db)
    assert result == {"kind": "interval_change", "plan_code": "starter", "interval": "year", "effective_at": None}
    assert seen == [("sub_owned", "pri_starter_year", expected_mode)]
    assert db.pending is None


def test_tier_and_billing_frequency_change_require_separate_steps(monkeypatch):
    db = PlanConnection(plan="starter", price="pri_starter_month")
    monkeypatch.setattr(billing_app, "price_details", lambda price: ("starter", "month"))
    with pytest.raises(HTTPException) as error:
        billing_app.preview_paddle_plan_change(
            "owned_company", billing_app.PlanChangeRequest(plan_code="growth", interval="year"), None, db,
        )
    assert error.value.status_code == 409


def test_verified_webhook_keeps_advanced_access_until_downgrade_date(monkeypatch):
    class ProvisionConnection:
        def __init__(self, effective_at):
            self.effective_at = effective_at
            self.sql = ""
            self.plan = None
            self.state = "pending"

        def execute(self, sql, params=None):
            self.sql = sql
            if "INSERT INTO tenant_entitlements" in sql:
                self.plan = params[1]
            if "SET state = 'effective'" in sql:
                self.state = "effective"
            return self

        def fetchone(self):
            if "FROM paddle_checkout_intents AS i JOIN paddle_subscriptions AS s" in self.sql:
                return {"tenant_id": "owned_company", "plan_code": "scale",
                        "checkout_price_id": "pri_scale", "current_price_id": "pri_starter",
                        "status": "active", "period_start": datetime.now(timezone.utc) - timedelta(days=1),
                        "period_end": datetime.now(timezone.utc) + timedelta(days=14)}
            if "FROM paddle_plan_changes" in self.sql:
                return {"subscription_id": "sub_owned", "from_plan_code": "scale",
                        "to_plan_code": "starter", "to_price_id": "pri_starter",
                        "effective_at": self.effective_at, "state": self.state}
            return None

    monkeypatch.setattr(fulfillment, "_plan_for_price", lambda *args: "starter")
    before = ProvisionConnection(datetime.now(timezone.utc) + timedelta(days=7))
    assert fulfillment._provision_if_ready(before, "sub_owned") is True
    assert before.plan == "scale"
    after = ProvisionConnection(datetime.now(timezone.utc) - timedelta(days=1))
    assert fulfillment._provision_if_ready(after, "sub_owned") is True
    assert after.plan == "starter"
    assert after.state == "effective"
