# AI-POD monetization proposal and presentation guide

**Supervisor briefing | Simple English | 3 November 2026**

## Proposal in one paragraph

AI-POD can sell recommendation API access through three subscription plans: Starter, Pro, and Advanced. A company chooses monthly or yearly billing, sees a price in its local currency, and pays through Paddle. A signed Paddle message updates our database and unlocks the correct access. The owner can later manage billing in Paddle's hosted customer portal. This flow is **built and tested in sandbox**, including an upgrade and cancellations. We propose completing the live-readiness steps below before taking real payments.

## Why this matters

The product needs a clear path from sign-up to a paid plan. It also needs a reliable way to change access when the plan changes. The billing flow gives customers a simple checkout and gives the team a database record for each verified subscription event.

## Proposed offer

| Plan | Sandbox test price | Yearly test price | Position |
| --- | ---: | ---: | --- |
| Starter | USD $10/month | USD $100/year | Small teams starting with the API |
| Pro | USD $40/month | USD $400/year | Teams with higher usage |
| Advanced | USD $120/month | USD $1,200/year | Teams needing the largest tier |

Each Paddle sandbox price currently has a **7-day, card-required trial**. Paddle has local starting prices for the UK, Ireland, and Australia. These numbers are test catalog values. We still need business approval and a cost review before using them as live prices.

A separate older idea is a **14-day trial without a card**. It should not be described as the same offer. The live trial policy needs one decision.

## How the flow works

**Sign in -> choose a plan -> Paddle checkout -> verified webhook -> database plan -> API access.**

Paddle takes the payment information. Our browser shows Paddle's localized total. Our server checks the signed Paddle message, records the customer and subscription, and grants the correct plan. When Paddle later says the subscription is canceled, access changes accordingly. The Manage subscription button opens a separate Paddle-hosted page for the subscribed company.

## What we have evidence for

| Sandbox action | Observed outcome |
| --- | --- |
| Declined card | Decline shown to the customer; no paid access |
| Successful checkout | Completed transaction; signed webhook returned 200; Starter trial and access saved |
| Upgrade to Pro | Subscription changed without immediate billing; Pro price and access limits saved |
| Cancel at next billing period | Subscription remained trialing and access continued |
| Cancel immediately | Subscription became canceled and paid access stopped |

The upgrade test exposed a handler error. We fixed it, replayed the notification, and confirmed the database had the correct Pro plan. This is a useful example of why webhook delivery and database state must be checked together.

## Tools used

| Tool | Role in the work |
| --- | --- |
| Paddle sandbox, MCP, Paddle.js, Paddle Python SDK | Test catalog, checkout, subscription actions, verified webhooks, and billing portal sessions |
| FastAPI and Python | Account and billing endpoints |
| PostgreSQL | Customer, subscription, transaction link, and access records |
| Docker Compose | Local multi-service sandbox |
| Cloudflare Quick Tunnel | Temporary HTTPS address for Paddle webhooks |
| Git and pytest | Change history and focused checks |

The Paddle MCP controlled real sandbox test data. We used `psql` for direct database checks because no database MCP was connected.

## Decisions and work before live launch

1. **Approve the commercial offer:** prices, plan limits, yearly discount, free-trial length, and whether a card is required.
2. **Deploy on a stable HTTPS domain:** replace the temporary tunnel and configure Paddle's live checkout domain and webhook destination.
3. **Prepare the live Paddle account:** complete business verification and payout setup.
4. **Complete operations:** review tax, terms, refunds, support, usage metering, quota enforcement, alerts, and reconciliation.
5. **Verify the final deployment:** repeat checkout, webhook, portal, upgrade, and cancellation checks in a controlled release plan.

No real payment has been taken by this project test. Sandbox card numbers are only for the test environment. Existing Paddle products, prices, notification destination, customers, subscriptions, and transactions are system records to keep.

## How to explain it to the supervisor

Use these short lines as a five-minute talk. You can read them almost as written.

### Step 1 - Start with the goal

Say: **"My part was the monetization flow. I wanted a company to choose a plan, complete checkout, and get the right API access."**

### Step 2 - Show the customer path

Say: **"The company signs in, chooses Starter, Pro, or Advanced, and selects monthly or yearly billing. Paddle shows the local price and opens checkout."**

Show: the Usage & plans tab and the Subscribe button.

### Step 3 - Explain the server check

Say: **"After checkout, Paddle sends a signed message to our server. We check that message before saving the plan. The browser alone cannot turn on paid access."**

Show: the simple flow above or the webhook/database section of the work-process guide.

### Step 4 - Explain subscription changes

Say: **"I tested an upgrade, a future cancellation, and an immediate cancellation. A future cancellation keeps access until the end date. An immediate cancellation removes paid access."**

### Step 5 - Explain the billing portal

Say: **"The AI-POD workspace and Paddle's customer portal are separate. The customer portal is for payment methods, cancellations, and invoices. It opens only for the company that owns the subscription."**

### Step 6 - Give the evidence

Say: **"The successful sandbox checkout created a transaction and subscription, the webhooks returned success, and the database showed the correct plan. A declined card did not grant access."**

### Step 7 - End with the next decision

Say: **"The sandbox flow works. Before live payments, we need approved prices and trial rules, a stable domain, a verified live Paddle account, and final operations checks."**

## Simple answers to likely questions

**Is this taking real money now?** No. The tests used Paddle sandbox cards.

**Why do we need webhooks?** They are Paddle's signed updates to our server. They keep access in sync even when a subscription changes later.

**Why are there two portals?** AI-POD is the product workspace. Paddle hosts the billing management page.

**What happens if a customer cancels for later?** Access stays until Paddle changes the subscription status.

**What is still open?** Final commercial choices and the production setup listed above.

**Can we reuse the test prices live?** Only after the supervisor approves them and we check costs and margins.

## Supporting files

- Full simple-English work guide: `docs/monetization_work_process_simple.md`
- Paddle sandbox product and price mapping: `docs/paddle_sandbox_catalog.md`
- Implementation: `static/portal/portal.js`, `billing_service/app.py`, `billing_service/fulfillment.py`

Paddle reference: https://developer.paddle.com/webhooks/about/signature-verification/
