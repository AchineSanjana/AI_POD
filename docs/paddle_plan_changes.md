# Changing a Paddle sandbox plan

This branch adds tier changes for an existing Starter, Pro, or Advanced subscriber. A customer must sign in to their own AI POD account; the server resolves the subscription from the signed-in tenant and never accepts a Paddle subscription ID from the browser.

| Current tier | Chosen tier | Access | Billing |
| --- | --- | --- | --- |
| Starter | Pro or Advanced | Switches after Paddle's verified `subscription.updated` webhook | Paddle previews and attempts the prorated charge now for an active subscription. During a trial, Paddle requires `do_not_bill`; the trial continues. |
| Pro | Advanced | Same as above | Same as above |
| Pro | Starter | Pro remains until the current period ends; Starter follows | No charge now. Paddle has the Starter price for the next renewal. |
| Advanced | Pro or Starter | Advanced remains until the current period ends; chosen tier follows | No charge now. Paddle has the lower price for the next renewal. |

Customers can switch monthly and yearly billing on their current tier. Paddle previews the change first. An active subscription uses immediate proration, so Paddle may charge or credit the difference; a trial keeps its trial and uses `do_not_bill`. Tier and billing frequency changes are separate actions. A declined immediate change leaves the old price in place. Plans in `past_due` status or with a scheduled cancellation/pause cannot change until that issue is resolved.

Paddle's item update takes effect on the Paddle subscription immediately, even when no money is collected. For a downgrade, `paddle_plan_changes` records the promised access end time before the Paddle API call. Verified webhooks keep the higher AI POD entitlement until that time. The signed entitlement read also stops granting the higher tier after that time if a renewal webhook is delayed. This preserves the remaining paid access while the next renewal uses the lower Paddle price.

## Existing database migration

Apply [003_plan_changes.sql](../billing_service/migrations/003_plan_changes.sql) to an existing billing PostgreSQL database before starting the updated billing service. Fresh databases get the table from `billing_service/schema.sql`. The migration only adds a table and index; it does not delete customers, subscriptions, transactions, or notification destinations.

The running sandbox service must use a Paddle sandbox API key with `subscription.read` and `subscription.write` permissions. The existing `PADDLE_ENV=sandbox`, catalog price IDs, notification destination, and signing secret remain required. No new client-side API key is needed.
