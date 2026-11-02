# AI-POD monetization work process

**Plain-English project guide | Sandbox status: tested | 3 November 2026**

## The idea in one minute

AI-POD sells access to its recommendation API. A company signs in, chooses a plan, and pays through Paddle. Paddle tells our server about changes using signed messages called webhooks. Our database stores the current plan and decides whether the company may use paid features.

This work has been tested in **Paddle sandbox**. Sandbox uses test cards and does not take a real payment. It is not a live launch.

## What each package means

Starter, Pro, and Advanced are the **three publicly priced Paddle sandbox products**. Enterprise has a separate sandbox product and a custom quote route, with no public fixed price. The USD amounts below are test prices awaiting cost and business approval. Country totals shown at checkout come from Paddle.

| Package | Sandbox USD price | Personalized responses | Accepted tracking events |
| --- | --- | ---: | ---: |
| Starter | $10/month or $100/year | 100,000 | 1,000,000 |
| Pro | $40/month or $400/year | 1,000,000 | 10,000,000 |
| Advanced | $120/month or $1,200/year | 5,000,000 | 50,000,000 |
| Enterprise | No set price; quote required | Contract-specific | Contract-specific |

The numbers in the last two columns are **included allowance values**, not proven hard caps. The current billing code stores them for a subscription period. It does not yet stop requests at an exact usage limit or charge for extra events. A yearly subscription currently receives the same numeric allowance for its yearly period as the monthly price receives for its monthly period; this must be reviewed before live annual sales.

### Starter: first integration

Starter suits a small company trying its first recommendation API integration. It has a hosted tenant model and API. The catalog describes one business workspace and standard onboarding; the business-count rule still needs an enforcement review. Its configured rate policy is 120 requests per minute. The benefit is a lower starting price with a clear initial capacity target. The rate value is stored in entitlement data; it is not a promised throughput guarantee.

### Pro: growing usage

Pro raises the personalized and tracking-event allowances to ten times Starter. Its configured rate policy is 600 requests per minute. It suits a company with more catalog activity and traffic. The benefit is more capacity without moving to a negotiated contract. The internal code calls this tier growth; the customer-facing name is Pro.

### Advanced: larger integrations

Advanced raises both allowances to five times Pro. Its configured rate policy is 3,000 requests per minute. It suits larger integrations that need a capacity review. The benefit is more room for traffic and event signals. The current product description does not promise a service-level agreement or dedicated infrastructure.

### Enterprise: custom proposal

Enterprise is for a company whose volume, integration, data mapping, support, or contractual needs require a scoped pilot and a negotiated quote. The Enterprise card and detailed purchase section have been removed from the current portal. The team retains the sandbox product, quote API, and webhook provisioning, but a company cannot start Enterprise checkout on this page. An Enterprise quote must exceed Advanced's 5 million personalized responses, 50 million accepted events, and 3,000 requests-per-minute setting. An existing subscriber can be moved to the quote by an operator on its current Paddle subscription. No service-level agreement or support scope is automatic; these need a separate agreement.

All priced tiers use the same core product path: a company account, dataset onboarding, hosted recommendations, two AI-POD API keys, usage visibility, and Paddle billing management. A model still needs company data and setup before it can produce useful personalized results.

## What the word event means

Here an **accepted tracking event** is one valid action sent by a company's website to the AI-POD tracking API. Allowed actions are product view, click, add to cart, and purchase. A shopper who views a product and then clicks it produces **two** tracking events. One accepted API call counts as one event; it is not a number of products sold or a payment charge.

The **Paddle webhook events** mentioned later are different. They are payment and subscription messages, such as subscription.updated. They do not use the package's tracking-event allowance.

A **personalized response** is a successful, nonempty model-backed recommendation response. Fallback or empty results are separate operational outcomes. The proposed commercial meter is personalized responses; tracking-event allowances are for capacity planning. The usage pipeline is still shadow metering and is not a reconciled live invoice or an exact quota counter.

## The customer journey

1. A company owner signs up or signs in to the AI-POD workspace.
2. The owner opens **Usage & plans** and chooses Starter, Pro, or Advanced. They can switch between monthly and annual billing.
3. The page asks Paddle for a price preview. Paddle chooses the local currency and returns the displayed total. The page does not calculate that total.
4. **Subscribe** opens Paddle's one-page checkout overlay. Paddle handles the card details. On completion, the browser goes to **Welcome**.
5. Paddle sends signed webhook messages to our server. Our server checks the signature, then saves the customer, subscription, and transaction link in PostgreSQL.
6. The account receives access only after the verified server message confirms an active or trialing subscription. AI-POD then issues the company's public website key and private backend key.
7. Later, the owner can use **Manage subscription** to open Paddle's separate, hosted customer portal for billing changes and invoices.

The AI-POD workspace and Paddle's customer portal are **two different pages**. The Paddle portal opens only for the company account that owns a Paddle subscription.

## What was built, step by step

### 1. Picked a payment route

We moved the test plan from PayHere to Paddle sandbox. This let us test checkout, recurring plans, free trials, subscription changes, and webhook delivery without real charges.

### 2. Created the sandbox catalog

We created one Paddle product for each publicly priced tier and attached monthly and annual prices. Each public Paddle price has a **7-day trial that asks for a payment method**. We also created a permanent Enterprise product. Its recurring price is created only after a company quote is approved; it has no automatic trial.

Paddle also has UK, Ireland, and Australia price overrides. The full country values and Paddle IDs are in `docs/paddle_sandbox_catalog.md`. The pricing page uses Paddle's returned localized totals.

There is also an older **14-day trial without a card** described in the wider monetization plan. It is a different route from the 7-day Paddle checkout trial. The team must choose one clear live policy.

### 3. Built checkout and kept secrets on the server

The browser uses a sandbox `test_` token to ask Paddle for price previews and open checkout. The secret Paddle API key stays in the billing server. A webhook signing secret verifies Paddle messages. Neither secret belongs in browser code.

The AI-POD public key (`pk-`) is for a company's website. The AI-POD private key (`sk-`) is for that company's backend. These two API keys are **not** Paddle credentials.

### 4. Saved the billing result

Paddle sends `customer.created/updated`, `transaction.completed`, and `subscription.created/updated/canceled` webhooks. The handler checks the signature using the original message body before changing the database. It can handle repeated and out-of-order messages. PostgreSQL mirrors customers, subscriptions, checkout intents, and access records.

Access is allowed for `active` and `trialing`. A cancellation scheduled for later keeps access until the actual status changes. A `canceled` subscription does not grant paid access.

### 5. Added customer self-service

The Manage subscription button asks the server for a fresh Paddle customer portal link. The server uses the signed-in company to find its Paddle customer ID. The browser never chooses a customer ID. Paddle hosts the billing screen.

During review, clicks from the `aipod` company returned a clear reason: that company has no linked Paddle subscription. Another company with a sandbox subscription could mint a portal link. The button now explains that checkout must be completed with the same company account first.

In Docker, PostgreSQL stores account, Paddle mirror, entitlement, and processed-webhook records in the ai_pod_paddle_sandbox_db volume. The mirror stores the current plan; Paddle sandbox holds detailed subscription history.

## Tools and why we used them

| Tool | Simple meaning | What it did here |
| --- | --- | --- |
| Git | Change history | Saved the implementation in commits |
| Docker Compose | Runs the local app parts together | Started the web gateway, app, billing service, and database |
| PostgreSQL and psql | Database and database checker | Stored billing state and let us check rows directly |
| Paddle sandbox and MCP | Test payment account and connected control tool | Created/read catalog and subscription state; changed and checked a test subscription |
| Paddle.js | Checkout code in the browser | Previewed local totals and opened the payment overlay |
| Paddle Python SDK | Paddle code on the server | Verified webhooks and minted customer portal sessions |
| FastAPI and Python | Server code | Ran authenticated account and billing routes |
| Cloudflare Quick Tunnel | Temporary public HTTPS address | Let Paddle reach the local sandbox webhook |
| pytest | Automated checks | Checked key billing behavior during development |

There was no connected database MCP. We checked the local PostgreSQL database through the app's Docker stack and `psql`.

## What the real sandbox test showed

| Test | Result |
| --- | --- |
| Declined test card | Checkout showed a decline message; no subscription access was granted |
| Successful test card | Transaction completed; customer and trialing Starter subscription were mirrored; webhooks returned HTTP 200 |
| Immediate upgrade | Starter changed to Pro with `do_not_bill`; the Pro price and limits appeared in the database; no new transaction was charged |
| Scheduled cancellation | Status stayed `trialing`, a future cancellation was recorded, and access stayed on |
| Immediate cancellation | Status became `canceled`, the webhook was accepted, and paid access turned off |

One upgrade webhook first failed with HTTP 409 because the handler still expected the checkout's original price. We fixed that rule, replayed the notification, and confirmed HTTP 200 and the correct Pro record. The failed delivery remains in the event history.

## What to check before live use

1. Choose and approve live prices, tier limits, and one trial policy.
2. Decide whether annual customers should receive twelve monthly allowances, a different yearly allowance, or another reviewed rule.
3. Replace the temporary tunnel with a stable HTTPS domain and production deployment.
4. Finish Paddle live-account verification, domain setup, payout setup, and any required business review.
5. Review tax, terms, refunds, and customer support process.
6. Confirm usage counting, quota enforcement, reconciliation, alerts, and a real customer portal click on the final deployment.
7. Run a controlled live test only after the above steps are approved.

**Keep the sandbox products, prices, notification destination, customers, subscriptions, transactions, and database rows. They are part of the test system's working state.**

## How to verify the flow yourself

1. Open the AI-POD Usage & plans tab. Check the three tiers, monthly/yearly switch, and Paddle's displayed local totals.
2. In Paddle sandbox, open Events > Notifications. Check that the subscription and transaction notifications show successful delivery. A failed historical delivery can remain visible after a successful replay.
3. In PostgreSQL, compare the subscribed company's record in the paddle_subscriptions table with its tenant_entitlements record. The plan, status, and access limits should agree.
4. Sign in as the company that owns the Paddle subscription before selecting Manage subscription. This opens Paddle's separate billing portal. A different company account should not get that portal link.

## Where the implementation lives

- Pricing and button behavior: `static/portal/portal.js`, `static/portal/index.html`
- Webhook and portal session: `billing_service/app.py`, `billing_service/paddle.py`
- Billing database and access state: `billing_service/schema.sql`, `billing_service/fulfillment.py`
- Account routes: `src/api/accounts.py`
- Sandbox catalog mapping: `docs/paddle_sandbox_catalog.md`

Paddle references: https://developer.paddle.com/paddle-js/methods/paddle-checkout-open/ ; https://developer.paddle.com/webhooks/about/signature-verification/ ; https://developer.paddle.com/build/trials/create-trial/
