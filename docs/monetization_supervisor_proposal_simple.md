# AI-POD monetization proposal

**Supervisor briefing | Simple English | 3 November 2026**

## Proposal in one paragraph

AI-POD has three publicly priced Paddle sandbox plans: Starter, Pro, and Advanced. Enterprise now has a separate product and custom quote path: an operator approves terms before the company sees a private checkout. A company sees a localized Paddle total and completes checkout; a signed Paddle message updates database access. The three public tiers were tested in sandbox. The new Enterprise checkout still needs an end-to-end sandbox purchase. Prices, annual allowances, usage enforcement, and the live account need approval before real payments.

## Why this matters

The product needs a clear path from sign-up to a paid plan. It also needs a reliable way to change access when the plan changes. The billing flow gives customers a simple checkout and gives the team a database record for each verified subscription event.

## Package comparison

| Package | Sandbox USD price | Personalized responses | Accepted tracking events |
| --- | --- | ---: | ---: |
| Starter | $10/month or $100/year | 100,000 | 1,000,000 |
| Pro | $40/month or $400/year | 1,000,000 | 10,000,000 |
| Advanced | $120/month or $1,200/year | 5,000,000 | 50,000,000 |
| Enterprise | Private checkout price after quote | Contract-specific | Contract-specific |

Each Paddle sandbox price currently has a **7-day, card-required trial**. Paddle has local starting prices for the UK, Ireland, and Australia. These numbers are test catalog values. We still need business approval and a cost review before using them as live prices.

A separate older idea is a **14-day trial without a card**. It should not be described as the same offer. The live trial policy needs one decision.

### Who benefits from each tier

**Starter** is for a first integration. It gives a company the hosted recommendation API, standard onboarding, and an initial allowance at the lowest test price. The catalog mentions one business workspace; that business-count rule still needs an enforcement review.

**Pro** is for more traffic and event signals. It has ten times Starter's personalized and event allowances. The configured rate policy rises from 120 to 600 requests per minute. Its benefit is growth without a custom contract. The code calls this tier growth, while the page says Pro.

**Advanced** is for larger integrations. It has five times Pro's personalized and event allowances, with a configured 3,000-request-per-minute policy. Its benefit is more capacity with a planned capacity review. It does not include a proven service-level agreement or dedicated infrastructure.

**Enterprise** is a paid pilot and negotiated route for a customer needing special volume, integration, data mapping, or support. The sandbox has an Enterprise product and a private checkout after an operator sets the agreed price and capacity. Every new Enterprise quote must exceed Advanced's three capacity values: 5 million personalized responses, 50 million accepted events, and 3,000 requests per minute. Service levels and delivery scope must still be agreed separately. An existing subscriber is upgraded on its current subscription by an operator.

All three priced tiers share the core AI-POD flow: company login, dataset onboarding, hosted recommendations, a public website key and private backend key, usage visibility, and access to Paddle's separate billing portal after subscription. The model must be trained on the company's data before personalized recommendations are useful.

## What the allowances actually count

An **accepted tracking event** is one valid website action sent to AI-POD: a product view, click, add to cart, or purchase. A view followed by a click is two events. This is not a Paddle billing webhook and is not a charge per purchase.

A **personalized response** is a successful, nonempty model-backed recommendation response. Fallback or empty results are tracked separately. The current plan numbers are allowance values in the entitlement record. The usage ledger is shadow metering: it is not yet reconciled for invoices and does not enforce an exact usage stop or event overage charge.

Annual allowance decision: the code currently applies the same numeric allowance to the whole current Paddle billing period, whether the price is monthly or yearly. A yearly buyer would therefore not automatically receive twelve times the monthly allowance. The supervisor must approve the annual rule before live sales.

The 120, 600, and 3,000 requests-per-minute values are configured policy values, not a proven throughput or service-level promise.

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

1. **Approve the commercial offer:** prices, tier limits, Enterprise sales route, annual usage allowances, yearly discount, free-trial length, and whether a card is required.
2. **Deploy on a stable HTTPS domain:** replace the temporary tunnel and configure Paddle's live checkout domain and webhook destination.
3. **Prepare the live Paddle account:** complete business verification and payout setup.
4. **Complete operations:** review tax, terms, refunds, support, usage metering, exact quota enforcement, alerts, and reconciliation.
5. **Verify the final deployment:** repeat checkout, webhook, portal, upgrade, and cancellation checks in a controlled release plan.

No real payment has been taken by this project test. Sandbox card numbers are only for the test environment. Existing Paddle products, prices, notification destination, customers, subscriptions, and transactions are system records to keep.

## How to explain it to the supervisor

Use these short lines as a five-minute talk. You can read them almost as written.

### Step 1 - Start with the goal

Say: **"My part was monetization: choosing a plan, completing checkout, and granting the right API access."**

### Step 2 - Compare the packages

Say: **"Starter is for a first integration. Pro gives ten times its usage allowances. Advanced gives five times Pro. Enterprise needs a custom quote."**

Show: the package comparison, then the Usage & plans tab.

### Step 3 - Explain events

Say: **"An event is a shopper action such as a view or click. A view and a click are two events. These are separate from Paddle's billing messages."**

### Step 4 - Explain the server check

Say: **"Paddle sends a signed message. Our server checks it before saving the plan and granting access."**

Show: the simple flow above or the webhook/database section of the work-process guide.

### Step 5 - Explain subscription changes

Say: **"I tested an upgrade and both cancellation types. Future cancellation keeps access; immediate cancellation removes it."**

### Step 6 - Explain the billing portal

Say: **"AI-POD is the product workspace. Paddle's separate portal handles billing for the subscribed company."**

### Step 7 - Give the evidence

Say: **"Successful sandbox checkout saved the right plan through a verified webhook. A declined card gave no access."**

### Step 8 - End with the next decision

Say: **"The sandbox checkout works. Live payments need approved prices, annual limits, reliable usage counting, and a stable domain."**

## Supervisor questions and short answers

**What exactly are we selling?** A hosted recommendation API and an allowance for personalized results, with tracking events for customer interaction signals. Company data and model setup are still required.

**Who pays: the shopper or the company?** The company subscribes to AI-POD. Its shoppers do not buy an AI-POD package.

**Why four names but only three public checkout buttons?** Starter, Pro, and Advanced have public prices. Enterprise checkout appears only in the requesting company's account after an operator approves a quote; an existing subscriber is upgraded on its current subscription.

**What is the practical difference between Starter, Pro, and Advanced?** Each step adds more included personalized responses, more accepted tracking events, and a higher configured rate value. The same basic product workflow remains available.

**What is an event?** A valid view, click, add-to-cart, or purchase sent to the tracking API. A view plus a click is two events. Paddle webhook messages are separate.

**Does a purchase event mean AI-POD charges a fee on the sale?** No. It is a tracking signal for the customer's own business. There is no revenue-share mechanism in this integration.

**What counts as a personalized response?** A successful, nonempty model-backed recommendation response. A fallback or empty result is a separate operational outcome.

**Are the allowance numbers hard limits today?** No. They are stored in the package entitlement. The usage pipeline is shadow metering, and exact quota enforcement still needs work.

**Will we charge when a customer exceeds the event allowance?** No automatic event overage charge is implemented. Any overage policy needs a commercial decision and reliable metering first.

**Does the yearly price include twelve times the monthly usage?** Not in the current code. The same number is attached to the current subscription period, so the yearly allowance needs an explicit rule before launch.

**Can we promise 120, 600, or 3,000 requests each minute?** Those numbers are policy settings, not measured or contracted throughput guarantees.

**What does Enterprise include?** Nothing is fixed yet. A pilot scope, price, capacity, support, and service levels would be written into a separate proposal and contract.

**Is this taking real money now?** No. The tests used Paddle sandbox cards.

**What happens in the seven-day Paddle trial?** The sandbox checkout asks for a card and creates a trialing subscription. No real money moves in the sandbox. A separate 14-day cardless idea also exists; the live choice is open.

**How are prices localized?** Paddle returns the visitor's displayed price. UK, Ireland, and Australia have sandbox overrides. Tax and final checkout totals come from Paddle, not from frontend arithmetic.

**Why do we need webhooks?** They are Paddle's signed updates to our server. They keep access in sync even when a subscription changes later.

**Why are there two portals?** AI-POD is the product workspace. Paddle hosts the billing management page.

**Why does Manage subscription sometimes not open?** The signed-in company must own a Paddle subscription. A different company account cannot open that customer's billing session.

**What happens on an upgrade?** The verified subscription update changes the mirrored price, product, and entitlement. The tested Starter-to-Pro upgrade used do-not-bill mode and made no new charge.

**What happens if a customer cancels for later?** Access stays until Paddle changes the subscription status.

**What happens on immediate cancellation or a declined card?** Immediate cancellation removes paid access. A declined test checkout did not create paid access.

**Where is the evidence?** Paddle sandbox notification delivery, the completed transaction and subscription, and the PostgreSQL customer, subscription, and entitlement records.

**How will we know the price is profitable?** Measure infrastructure, model training, support, payment fees, and actual usage by tenant. Compare those costs with revenue before approval.

**What is still open?** Final commercial choices and the production setup listed above.

**Can we reuse the test prices live?** Only after the supervisor approves them and we check costs and margins.

## Supporting files

- Full simple-English work guide: `docs/monetization_work_process_simple.md`
- Paddle sandbox product and price mapping: `docs/paddle_sandbox_catalog.md`
- Implementation: `static/portal/portal.js`, `billing_service/app.py`, `billing_service/fulfillment.py`

Paddle reference: https://developer.paddle.com/webhooks/about/signature-verification/
