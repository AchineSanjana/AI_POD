# AI-POD monetization work process

**Plain-English project guide | Sandbox status: tested | 3 November 2026**

## The idea in one minute

AI-POD sells access to its recommendation API. A company signs in, chooses a plan, and pays through Paddle. Paddle tells our server about changes using signed messages called webhooks. Our database stores the current plan and decides whether the company may use paid features.

This work has been tested in **Paddle sandbox**. Sandbox uses test cards and does not take a real payment. It is not a live launch.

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

We created one Paddle product for each tier and attached monthly and annual prices. Each Paddle price has a **7-day trial that asks for a payment method**. These are starting sandbox amounts, not approved live prices.

| Plan | USD monthly | USD yearly | What the test plan gives |
| --- | ---: | ---: | --- |
| Starter | $10 | $100 | 100,000 personalized results and 1,000,000 accepted events |
| Pro | $40 | $400 | 1,000,000 personalized results and 10,000,000 accepted events |
| Advanced | $120 | $1,200 | 5,000,000 personalized results and 50,000,000 accepted events |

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
2. Replace the temporary tunnel with a stable HTTPS domain and production deployment.
3. Finish Paddle live-account verification, domain setup, payout setup, and any required business review.
4. Review tax, terms, refunds, and customer support process.
5. Confirm usage counting, quota enforcement, reconciliation, alerts, and a real customer portal click on the final deployment.
6. Run a controlled live test only after the above steps are approved.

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
