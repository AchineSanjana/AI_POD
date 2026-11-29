# AI-POD billing worker: shadow metering

## Paddle sandbox checkout

The React Plans & Billing page uses Paddle.js in sandbox mode for Starter, Pro (internal code
`growth`), and Advanced (internal code `scale`). In a Paddle Sandbox account,
create monthly and yearly prices for each package, then create a client-side
token under **My account > Settings > Authentication**. Set `PADDLE_ENV=sandbox`,
`PADDLE_SANDBOX_CLIENT_TOKEN`, and all six price IDs listed in `.env.example`
on the billing API. The environment is required; an unset or non-sandbox value
blocks checkout. Set a default payment link in **Checkout > Checkout
configuration** to your HTTPS checkout page. The client token and price IDs
are returned to the browser; the webhook secret never is. The Plans page shows
only Paddle's `PricePreview()` formatted totals and opens the exact selected
price ID in a one-page overlay. The browser redirects to `/welcome` on checkout
completion, but only the signed webhook activates access.

Create a URL notification destination for `customer.created/updated`,
`transaction.completed`, and `subscription.created/updated/canceled`. Route its public HTTPS URL
to this billing API at `/v1/paddle/webhook`, and store its secret as
`PADDLE_SANDBOX_WEBHOOK_SECRET`. Keep the internal billing routes private. The
engine still reaches them through `BILLING_API_URL`. Apply the updated
`schema.sql` before testing.

The engine requests a random checkout intent tied to the logged-in company and
selected price. The React page opens Paddle Checkout with that intent in custom
data. A checkout completion in the browser never grants access. The billing
service verifies Paddle's HMAC signature, matches the intent and catalog price,
and records the event once before activating the entitlement. Subscription
updates then adjust status and billing period. Use Paddle's sandbox test card
`4242 4242 4242 4242` with a future expiry and any valid CVC. If updating an
existing billing database, apply `billing_service/migrations/001_scale_checkout.sql`
before offering Advanced. See the
[Paddle checkout quickstart](https://developer.paddle.com/paddle-js/about/)
and [webhook signature guide](https://developer.paddle.com/webhooks/about/signature-verification/).

This is a sandbox integration. Live release still requires approved prices,
company verification, shared atomic quotas, invoice and tax decisions,
reconciliation, and live Paddle approval.

## Package-first API keys (staged)

The isolated sandbox stack sets `BILLING_PACKAGE_FIRST_KEYS=true` and
`BILLING_ACCESS_ENFORCEMENT=true` on the engine. Signup creates an account but
no API keys. Selecting a Paddle plan and completing its seven-day trial checkout
creates a `trialing` subscription. The signed webhook mirrors that subscription;
only then can the account owner claim its first key pair at
`POST /v1/accounts/keys/claim`. Existing company keys are rejected when their
plan is inactive. A scheduled cancellation keeps access until Paddle changes
the subscription status to `canceled`. The Plans screen links to Paddle's hosted
cancellation and card management pages. Canceling does not automatically remove
the saved card.

The older internal trial grant route below remains for legacy integrations and
is not used by the React signup or Paddle checkout flow.

Apply the updated `schema.sql` to create `trial_grants` and `billing_account_tenants`. The private billing API accepts `POST /v1/internal/tenants/{tenant_id}/trial` with the internal token and `{"package_preference":"starter"}` or `growth`. A unique owner trial grant makes retries idempotent: the first 14-day UTC clock and package preference are retained. The signed entitlement response includes the grant ID and exact `trial_expires_at` timestamp. Business tenants are linked through `POST /v1/internal/tenants/{tenant_id}/billing-account` and share the owner's package and pooled usage; they cannot start a separate trial.

The engine's `MONETIZATION_KEY_GATING=true` mode creates company accounts without keys. A logged-in owner can activate one free trial in the portal; the engine verifies the billing service's signed response before issuing keys. Recommendation, tracking, and protected training requests are rejected after the entitlement expires. Key rotation leaves the same tenant and trial grant in place. Keep this mode **off** until the billing API/database are deployed, company verification and atomic usage caps are ready, and the signup/trial/expiry flow is tested on the live API. Sandbox checkout requires this mode and only a verified webhook can activate paid access.

This package has no imports from the recommendation engine and can be built and deployed independently. It records usage, exposes a private entitlement API, and receives public signed Paddle webhooks. It does not process live charges or enforce quotas.

The ledger distinguishes `recommendation_personalized`, `recommendation_fallback`, `recommendation_empty`, and `tracked_event`. The proposed commercial meter is successful, nonempty personalized responses. Fallbacks, empty responses, and accepted events remain visible for capacity planning and reliability checks; whether any event overage is charged is a later commercial decision.

1. Create a dedicated SQS standard queue with a dead-letter queue and least-privilege IAM: the engine needs `sqs:SendMessage`; this worker needs `sqs:ReceiveMessage` and `sqs:DeleteMessage`.
2. Create a private PostgreSQL database and apply `schema.sql` once (for example, `psql "$BILLING_DATABASE_URL" -f billing_service/schema.sql`). Restrict database access to the worker, read API, and operators. Provision a row in `tenant_entitlements` for each approved tenant using explicit, reviewed limits; no plan price is inferred from this table.
3. Set `BILLING_USAGE_QUEUE_URL` on both the engine and worker. Set `BILLING_DATABASE_URL` on the worker and read API only. Set `AWS_REGION` as needed.
4. Generate separate random secrets of at least 32 characters for `BILLING_INTERNAL_TOKEN` and `BILLING_SIGNING_SECRET`. Set them on the engine and read API. Keep the read API on a private network and restrict it to the engine; the token and signature are additional controls.
5. Build from the repository root with `docker build -f billing_service/Dockerfile -t ai-pod-billing-worker .` and `docker build -f billing_service/Dockerfile.api -t ai-pod-billing-api .`. Run the worker with the queue, database, and AWS credentials or instance role. Run the API with the database and both secrets; it listens on port 8001.
6. Set `BILLING_API_URL` on the engine to the read API's private origin. Set a unique `JWT_SECRET_KEY` of at least 32 bytes on every engine replica. Optionally set `BILLING_SHADOW_ENTITLEMENTS=true` to log would-exceed decisions after responses. A company owner can read its observed usage at `GET /v1/accounts/billing/usage` with its account session JWT or in the onboarding dashboard after login.
7. Reconcile the daily ledger with authenticated API access logs for at least 14 days before using it for charges or quotas. Watch SQS age, DLQ depth, worker errors, and count drift.

The worker consumes at least once delivery safely: `usage_events.event_id` is unique and the matching `daily_usage` increment commits in the same PostgreSQL transaction. Invalid messages are retried and should eventually move to the SQS dead-letter queue.

The signed entitlement response includes the current UTC billing period, plan code, limits, and observed counts. The engine checks its signature, tenant ID, and expiry, then caches it for 60 seconds. On a read API outage it may show a last-known copy for at most ten additional minutes. This read path is **not** a hard quota counter: queued events can make observed usage lag, and no billing decision is enforced from this snapshot.
