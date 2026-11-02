# AI-POD monetization plan and execution record

**Source:** `C:\Users\vglas\Downloads\AI_POD_Monetization_Plan.pdf` (October 2026)
**Review date:** 2026-11-01
**Status:** implementation in progress on branch `monetization`

## Decision

The PDF's B2B usage-based subscription model, separate billing boundary, paid enterprise pilots, and gradual rollout are good foundations. Launching its exact prices, limits, or payment flows now would be premature. The numbers are hypotheses, and the current engine has no audited usage ledger, shared quota counter, provider credentials, or proven cost per tenant. Start with shadow metering, then introduce entitlements and payments behind explicit release gates.

## What AI-POD actually sells

The customer is a **company/tenant**, not an end shopper. A company supplies its own customer, product, and interaction data. AI-POD normalizes it, trains four candidate recommenders, evaluates them, stores a winning model for that tenant, and serves ranked product or service suggestions through an authenticated API. A browser SDK and demo storefronts call the API and send views, cart actions, and purchases back as training signals. The platform also has configuration-driven onboarding, catalog sync, Shopify integration paths, fallback recommendations, and scheduled retraining. These are capabilities in this repository; they are not proof of sales uplift, a production Shopify app, or an enterprise SLA.

| Company use case | How the engine is used | Value to sell | Cost to account for |
| --- | --- | --- | --- |
| Telecom | Train on customer plans and service uptake; suggest relevant add-ons in a portal or call-center flow | Better add-on discovery and possible conversion lift | Initial schema work, model training, hosted inference, refreshes |
| Online retail or Shopify merchant | Load catalog and orders; show personalized or related products on pages; track purchase signals | More relevant product discovery and measurable order outcomes | Catalog size, page recommendation calls, event ingestion, feed sync |
| Grocery or fashion store | Use repeat purchases or product affinities in a storefront widget | Repeat purchase and cross-sell opportunities | Frequent catalog changes, tracking volume, retraining |
| Streaming or SaaS | Recommend content, features, or add-ons based on prior interactions | Engagement or adoption improvement | Large customer/item matrices, model memory and training |

The same API response may be a model-backed list, a popularity fallback, or an empty list. Only a **successful, nonempty personalized recommendation response** is the proposed primary billable unit. Fallback and empty traffic still consume infrastructure and need an abuse limit, but should not silently be charged as equivalent personalized value. A checkout, cart action, or customer conversion belongs to the company's business and is not itself a billable AI-POD recommendation request.

## Commercial model based on the engine

1. **One-time implementation fee for assisted onboarding.** Charge for custom data mapping, historical-data cleanup, Shopify or portal integration, and acceptance testing when AI-POD staff perform that work. Keep self-service CSV onboarding and a simple SDK integration eligible for a no-fee evaluation. Estimate the fee from actual engineering hours; do not bury custom integration costs in a $49 subscription.
2. **Monthly platform fee per tenant.** This pays for the isolated hosted model, storage, scheduled refresh, monitoring, and baseline support even when request volume is low. Each plan includes a monthly band of personalized recommendation responses.
3. **Usage band for personalized recommendations.** Meter successful, nonempty model-backed API responses by authenticated tenant. The browser SDK and direct backend callers both count. Count legacy and versioned routes consistently. Use prepaid bands and clear overage terms only after metering reconciliation and shared quota enforcement are proven.
4. **Capacity guardrails, initially not separate invoice lines.** Track accepted events, trained customer rows, catalog rows, and retraining runs to protect infrastructure. The existing data files do not prove monthly active customers, so call the limit **trained customer records** until MAU measurement is built. Extra training or very large catalogs can be quoted as add-ons after cost data exists. Do not bill tracked events until durable ingestion is verified.
5. **Enterprise contract.** A telecom or large retailer pays for a scoped pilot, custom integration, reserved capacity, agreed usage band, security review, and support. Offer a revenue-share component only after a controlled experiment can attribute incremental value.

For each candidate plan, calculate `gross margin = (revenue - attributable infrastructure - support - payment fees) / revenue`. At a 70% gross-margin target, a $49 Starter plan can carry at most **$14.70/month** of total attributable cost, $249 Growth at most **$74.70**, and $799 Scale at most **$239.70**. Those ceilings include training and support, so the PDF prices must be tested against real workloads before sale.

## Repository and deployment decision

**Best option now: keep one repository with a separately deployable billing service.** This is one product and one small engineering team, and the engine-to-billing event contract is still changing. Keeping `billing_service/` here lets one change update the engine emitter, worker, schema, and tests together. The billing worker must still run as its own container with its own PostgreSQL database, IAM role, secrets, monitoring, and release gate. Repository separation is not a substitute for those runtime boundaries or for hosted payment checkout.

Create a **new billing repository later** when a dedicated billing team needs independent access/release control, payment-provider code and finance workflows are substantial, and the versioned event/entitlement contracts have stabilized. At that point, move the independent `billing_service/` package and give it its own CI/CD. A separate repository today would add coordination and deployment overhead without fixing the current metering, authentication, and cost-validation gaps.

## Changes to the PDF proposal

1. **Validate pricing against value and costs.** The proposed USD prices ($49/$249/$799) and 10:1 event allowances remain experiments. Record compute, SQS, storage, support, and payment fees per tenant. Use `monthly attributable cost / (successful billable requests / 1,000)` for cost per 1,000 requests. Require a target gross margin and customer willingness-to-pay evidence before publishing prices. Recombee's current free allowance includes 100,000 requests, so the proposed trial allowance needs a compelling differentiated offer or revision.
2. **Define the meter precisely.** Count successful (`2xx`) recommendation responses under `/v1/recommendations` and legacy `/recommendations` by outcome: personalized, fallback, or empty. Only nonempty personalized responses are proposed for billing. Count validated, accepted `POST /v1/track` or `/track` separately as an operational meter. Exclude failed requests, health, docs, admin, SDK, and internal calls. Both public and private keys roll up to the authenticated tenant. Never include API keys, customer IDs, session IDs, product IDs, or payment data in billing telemetry.
3. **Make retries safe.** Each emitted usage record has a server-generated event ID. The billing consumer stores that ID under a unique constraint, then updates daily totals in the same database transaction. SQS can deliver a message more than once; a daily counter alone cannot deduplicate it.
4. **Separate admission from billing.** A `202` tracking response should mean the event was actually accepted for processing. Production/S3 mode now returns `503` if SQS send fails, so a client can retry; local demos still accept into an in-memory buffer. Event billing remains disabled until retry deduplication and end-to-end reconciliation are proven.
5. **Handle quotas across replicas.** The current in-memory rate limiter applies per API process. Monthly hard caps and spend caps require an atomic shared counter and signed, short-lived entitlement snapshots; a 60-second cache alone cannot enforce an exact cap. When the billing service is unavailable, use the last verified entitlement for a bounded grace period and alert operations. Never silently expand a customer's agreed spend cap.
6. **Reduce trial and fallback abuse.** A 30-day Growth trial and unlimited popularity fallback can create unbounded cost. Pilot a smaller capped trial. Cache fallback lists and apply a separate abuse limit even after the monthly personalized quota is exhausted.
7. **Do not assume a payment provider.** Stripe's published country list does not include Sri Lanka. PayHere supports recurring billing and a subscription manager, but merchant approval and exact commercial terms must be confirmed. Paddle may support a Sri Lankan software supplier, but payout onboarding must be confirmed for the actual legal entity and bank account. Use hosted checkout, verified webhooks, and a swappable provider adapter. Ask a Sri Lankan accountant to confirm tax and invoice treatment before charging.
8. **Treat enterprise claims as contractual work.** SLT is a target account, not a signed customer. A/B revenue-share requires randomized assignment, attribution rules, a baseline, and an agreed measurement window; this codebase does not yet have that mechanism. Do not promise an SLA until monitoring and incident processes can support it.

## Plan hypotheses to test

| Package | Proposed price | Personalized responses | Accepted events | RPM | Proposed package and validation |
| --- | ---: | ---: | ---: | ---: | --- |
| Free trial | $0 for 14 days | 5,000 total | 50,000 total | 20 | Choose a Starter or Growth evaluation; shared trial caps, no card or automatic charge; validate cost and activation |
| Starter | $49 | 100,000 | 1,000,000 | 120 | One tenant, standard onboarding, scheduled refresh; validate $14.70 cost ceiling |
| Growth | $249 | 1,000,000 | 10,000,000 | 600 | Larger catalog and traffic, support, controlled extra retrain; validate $74.70 ceiling |
| Scale | $799 | 5,000,000 | 50,000,000 | 3,000 | Capacity and support review before quote; validate $239.70 ceiling |
| Enterprise | Custom | Contract | Contract | Contract | Paid pilot, then negotiated terms |

The event numbers above are **safety allowances**, not extra billable units at launch. The PDF's customer/item capacities and training schedules need measured cost before publication. Annual prepay at 10 months for 12, request overages of $0.60/$0.35/$0.20 per 1,000, and LKR quotes are also hypotheses. No live charges or automatic overages should use these figures until validated and approved.

### Free-trial policy to implement before public launch

- Let a verified company select **Try Starter** or **Try Growth**. Both choices use the same 14-day, 5,000-personalized-response, 50,000-accepted-event, 20-RPM trial cap; the selected package is a sales preference, not a promise of the full paid allowance.
- Start the 14 days when the company explicitly activates the trial and receives API keys. This matches the package-first key flow but means data preparation uses some trial time; measure that friction and consider a separate onboarding period if needed. Record the UTC activation timestamp and an immutable trial grant ID. Allow one trial per verified company; changing the preferred package never resets the trial or its counters.
- Require no card for the trial. Do not create a paid subscription or charge automatically at expiry. Show remaining time and usage in the owner dashboard. Send an end-of-trial notice and offer explicit checkout for a paid plan.
- End personalization when either the 14 days or the personalized-response cap is reached; preserve account login, usage history, and an upgrade path. Accepted events and fallback traffic need separate abuse protection. A customer may ask for an operator-approved extension, recorded with a reason and audit trail.
- **Launch gate:** the current entitlement snapshots and usage ledger are read-only and may lag. Do not advertise or activate this public trial until shared atomic quota enforcement, trial-expiry behavior, company verification, and abuse limits are tested across API replicas. The numbers above are initial hypotheses, not final published terms.

### Account, key, and package lifecycle

The `tenant_id` is the permanent company identity. The account, catalog, model, usage ledger, trial grant, and subscription belong to that ID. API keys are replaceable credentials that map to it; a new key must never create a new tenant or reset trial/usage counters. The owner can log in with email and password and rotate a lost or exposed key pair. The previous pair is revoked, and the new pair resolves to the same tenant. In deployed S3 mode, API replicas refresh the shared key registry within 15 seconds; during that window an old cached key may still work, so high-security deployments need central per-request validation or push invalidation.

In opt-in package mode (`MONETIZATION_KEY_GATING=true`), signup creates the company account without API keys. The owner chooses the free evaluation in the portal; the private billing service creates one immutable tenant trial grant and returns a signed entitlement; only then does the engine issue the first key pair. The account login continues to work without a package. Paid checkout remains unavailable and must issue keys only after a verified payment webhook activates a tenant entitlement. At trial or paid-package expiry, keep the account and keys for renewal, but reject recommendation, tracking, and training requests with `403`. Rotation does not change the tenant, grant, or usage. Package mode is **off by default** until the billing service, company verification, shared quotas, and production behavior are proven. The legacy development flow still issues keys at signup. The monthly quantity limits are not yet enforced.

## Execution stages

### 0. Commercial and security gates

- [x] Add transactional database-backed signup/login storage with unique email and tenant constraints; keep PostgreSQL as the shared deployment target.
- [ ] Migrate existing account records, configure the production database, and verify signup/login through the deployed API.

- [ ] Recruit 3–5 design partners and record their workflows, volumes, alternatives, and willingness to pay.
- [ ] Measure production cost by tenant and load-test each proposed tier.
- [ ] Resolve existing API auth and tenant-isolation test failures before any billing launch.
- [ ] Confirm legal entity, domestic tax advice, provider acceptance, bank payouts, terms, and refunds.

### 1. Shadow metering — current engineering milestone

- [x] Define a minimal, PII-free usage event contract that distinguishes personalized, fallback, empty, and tracking outcomes.
- [x] Add opt-in, best-effort usage emission from recommendation and tracking endpoints to a dedicated SQS queue.
- [x] Add a separate billing worker with a PostgreSQL event ledger and atomic daily rollups.
- [x] Reject production tracking events when SQS cannot accept them; do not meter rejected events.
- [x] Test endpoint counting, payload safety, duplicate delivery, and failure isolation locally.
- [ ] Deploy an isolated queue, database, and worker; reconcile daily totals with access logs for 14 days.
- [ ] Measure missing telemetry and correct it before any invoice or hard cap uses the ledger.

### 2. Entitlements and quotas

- [x] Build a private, authenticated read API for signed entitlement snapshots and an account-session endpoint scoped to the owner's tenant.
- [x] Add bounded engine caching and opt-in shadow would-exceed decisions; no enforcement yet.
- [x] Require a unique session JWT secret and disable predictable demo API keys in production/S3 mode.
- [ ] Add an atomic shared quota counter and per-tenant spend-cap calculation.
- [ ] Add cached popularity fallback and separate abuse limits.
- [ ] Run shadow decisions against real traffic before enabling enforcement; test multi-replica behavior and billing outages.
- [ ] Build trial activation, one-grant-per-company protection, expiry handling, owner countdown, and an explicit upgrade path; test with shared quota enforcement before offering the trial publicly.

### 3. Payments and invoices

- [x] Stage PayHere Sandbox recurring checkout, server-side checkout hashes, signed callback verification, idempotent order recording, and paid-entitlement activation behind configuration; local callback tests pass.
- [ ] Complete a real PayHere Sandbox browser payment and public HTTPS callback test with domain-specific merchant credentials; compare PayHere portal events with the billing ledger.
- [ ] Obtain an approved live merchant account and payout route; review the sandbox checkout and webhook implementation for production use.
- [ ] Build immutable invoice records, tax calculations approved by an accountant, and reconciliation.
- [ ] Add dunning, grace periods, upgrades, downgrades, and refunds with explicit state transitions.

### 4. Customer and finance surfaces

- [x] Show observed metered usage and provisional plan limits to the tenant owner in the onboarding dashboard.
- [x] Add a first-party customer portal for account access, guided CSV onboarding, model status, integration, usage, and package information.
- [ ] Show approved prices and terms; add spend-cap controls and invoice history after the payment and legal gates.
- [ ] Add finance-only reconciliation and revenue reports; keep financial roles separate from API keys.
- [ ] Publish pricing and legal pages only after commercial, tax, and operational review.

### 5. Enterprise pilot

- [ ] Scope an SLT or other enterprise paid pilot with data-processing terms and baseline metrics.
- [ ] Implement controlled experiments before offering revenue share.

## Current architecture and release gate

The engine sends usage to a dedicated queue and reads signed entitlement snapshots from a private billing API. The billing worker and API own the PostgreSQL ledger; the engine has no billing database credentials. Usage emission is opt-in through `BILLING_USAGE_QUEUE_URL`; entitlement reads are opt-in through `BILLING_API_URL` and two shared secrets. The PayHere Sandbox hosted checkout path is staged behind merchant credentials and package gating. A verified PayHere callback can activate an entitlement and the account owner can then obtain API keys. This implementation does **not** enforce shared quotas, calculate live charges, issue tax invoices, or support production renewals. The billing code remains packaged independently under `billing_service/`.

Local focused billing, account, and engine tests pass. A real PayHere Sandbox card and callback test is still pending merchant credentials, a public HTTPS callback, and a deployed billing database. Live deployment, reconciliation, shared quota enforcement, approved prices, and live merchant approval remain release gates. The owner dashboard intentionally says usage may lag and shows no live charges.

The customer portal is served at `/portal` by the same FastAPI origin. It reads real account, onboarding, and usage APIs and does not display simulated payments or activated trials. S3-mode onboarding now stores raw CSVs and per-tenant configuration in S3 and has a mocked S3 end-to-end test; this code still needs deployment and a live AWS smoke test. The built-in training thread recovers interrupted jobs after a single-container restart but is not coordinated across replicas. Production release still requires company verification, reviewed customer terms, operational monitoring, and a merchant account for checkout. See [AWS onboarding deployment](aws_onboarding.md).

Recent browser activity can adjust the next recommendation through the optional session ranking layer. An unknown customer remains `fallback: true` even when recent views improve ordering, so this traffic remains outside the proposed model-backed billable meter. See `docs/realtime_personalization.md`.

## Payment provider research (2026-11-01)

**Conditional first choice for global self-service subscriptions: Paddle.** Its public pay-as-you-go price is 5% plus $0.50 per checkout transaction, with no monthly fee. Sri Lanka is absent from Paddle's unsupported supplier-country list, but account approval and the actual payout route must be confirmed for AI-POD's legal entity. Use fixed monthly subscriptions with included recommendation allowances at launch; keep usage and caps in AI-POD's own ledger. Paddle's native usage-balance product is in early-access beta and does not yet bill overage, so it is not a substitute for AI-POD's planned quota and reconciliation work. A $49 subscription has a $2.95 base Paddle transaction fee before any payout or currency costs. Paddle's international SWIFT payouts may incur $15 per transfer, and its minimum payout threshold is $100.

**Lowest commitment for a local paid pilot: PayHere Lite or an agreed bank transfer.** PayHere Lite has no monthly fee and charges 3.3% per payment, but its current support documentation limits Lite to one-time payments and LKR 50,000 per payment/LKR 200,000 per month. Automated recurring billing requires PayHere Plus (LKR 3,990/month plus 2.99% processing; foreign-currency acceptance adds 1% and is settled in LKR). USD settlement has separate approval, a Seylan Bank business foreign-currency account, and a 3.99% Plus processing rate. PayHere is useful when Sri Lankan billing and payout are the priority, but it is not the cheapest low-volume automated subscription route.

**Alternative: Lemon Squeezy.** It explicitly lists Sri Lanka for bank payouts, supports metered subscriptions, and has no monthly fee. Its base 5% plus $0.50 transaction fee can gain 0.5% for subscriptions and 1.5% for payments outside the US; payout/FX fees can also vary. Metered charges are retrospective and have a $0 initial checkout unless a setup fee is configured, so a fixed platform fee plus prepaid allowance needs careful product modeling. Store activation and identity review are required.

Stripe's direct payment account list still does not include Sri Lanka. None of these providers is free per transaction. Do not put provider-specific charge or webhook code into production until the merchant account and bank payout path are approved, prices are validated, and the 14-day usage reconciliation gate is met.

## Sources checked on 2026-11-01

- [Original PDF](file:///C:/Users/vglas/Downloads/AI_POD_Monetization_Plan.pdf)
- [Recombee pricing](https://www.recombee.com/pricing)
- [Stripe global availability](https://stripe.com/global)
- [PayHere recurring billing](https://support.payhere.lk/recurring-billing) and [subscription manager](https://support.payhere.lk/api-%26-mobile-sdk/subscription-manager-api)
- [Paddle supplier support](https://www.paddle.com/help/start/account-verification/which-countries-are-supported-by-paddle) and [payout process](https://www.paddle.com/help/manage/get-paid/when-and-how-do-i-get-paid)
- [Paddle pricing](https://www.paddle.com/pricing), [usage billing beta](https://developer.paddle.com/build/usage-based-billing/), and [payout fees](https://www.paddle.com/help/manage/get-paid/is-there-a-fee-taken-for-payouts)
- [PayHere plan limits](https://support.payhere.lk/limits-and-fees) and [USD payouts](https://support.payhere.lk/usd-payouts)
- [Lemon Squeezy pricing](https://www.lemonsqueezy.com/pricing), [additional fees](https://docs.lemonsqueezy.com/help/getting-started/fees), [supported payout countries](https://docs.lemonsqueezy.com/help/getting-started/supported-countries), and [usage billing](https://docs.lemonsqueezy.com/help/products/usage-based-billing)
