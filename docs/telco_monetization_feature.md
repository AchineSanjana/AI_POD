# Three tier monetization feature branch

Branch: `feature/telco-paddle-monetization`. This branch starts at `main` and
includes Starter, Pro, and Advanced billing alongside the team's React frontend.
There is no Enterprise tier. The Mobitel page at `/telco` is a storefront
demonstration of the recommendation engine. Companies use the existing AI-POD
signup and login pages, then choose a plan at `/dashboard/plans`.

## Local sandbox stack

### Review the plans on a teammate's computer without Docker

Run the normal project commands in two terminals:

```powershell
$env:BILLING_PACKAGE_FIRST_KEYS = "true"
$env:BILLING_ACCESS_ENFORCEMENT = "true"
venv\Scripts\python.exe -m uvicorn src.api.app:app --host 127.0.0.1 --port 8000 --reload
```

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`, sign in, and select **Plans & Billing**. Vite
shows all three tiers, limits, and trial/cancellation guidance. If the private
billing service is absent, the development screen clearly says **Local preview**;
it shows no invented price and disables checkout. This is enough to review the
frontend and merge the branch. Actual Paddle prices, card checkout, webhooks,
and key claiming require a connected sandbox billing service and a public HTTPS
webhook URL. Deployment of the main app belongs to the deployment owner.
Keep both billing flags enabled when deploying monetization; otherwise the
legacy signup behavior still issues keys immediately.

### Isolated payment test stack

The existing `ai_pod` Docker project uses port 8080. The feature stack uses a
different project name, port 8081, and its own Postgres and application volumes.
Its ignored `.env.paddle-feature.local` holds this stack's webhook secret.

```powershell
docker compose -p aipod_telco_monetization --env-file .env.paddle-feature.local -f compose.paddle-sandbox.yml --profile tunnel up -d --build
```

Open `http://127.0.0.1:8081/signup` to create an account, then sign in and open
`http://127.0.0.1:8081/dashboard/plans`. The page previews localized monthly
and annual prices and opens Paddle sandbox checkout. The Mobitel demo is at
`http://127.0.0.1:8081/telco`.

The Paddle sandbox catalog has a seven day trial on each paid price. Signup
creates an account without API keys or a trial. The customer selects Starter,
Pro, or Advanced and completes Paddle checkout using test card
`4242 4242 4242 4242`, any future expiry, and any valid CVC. A verified Paddle
webhook grants trial access. The success route is `/welcome`; the customer then
opens **API Keys** and claims the key pair once. Existing company keys cannot
call the API while their Paddle plan is inactive. No live payment is taken.

The **Cancel before trial ends** button opens Paddle's hosted cancellation page.
Cancel before the trial ends to stop the first charge. Access continues until
Paddle changes the subscription status at the end of the trial. The customer
can manage or remove a saved card separately in the Paddle customer portal;
canceling the subscription does not itself delete the card.

## Public tunnel

The Cloudflare Quick Tunnel hostname changes when the tunnel is recreated.
Find the current HTTPS hostname in the feature tunnel logs:

```powershell
docker logs aipod_telco_monetization-tunnel-1 2>&1 | Select-String trycloudflare.com
```

After a hostname change, update the Paddle sandbox default payment link to
`https://CURRENT-HOST/static/paddle-payment-link.html` and update the feature
notification destination `ntfset_01m8k6ee4hxs8hs6y9mkdsyvyg` to
`https://CURRENT-HOST/v1/paddle/webhook`. Keep the same destination and its
signing secret. Both are under Paddle Sandbox: **Checkout > Checkout
configuration** and **Events > Notifications**. The tunnel is temporary; use
a stable HTTPS domain for a persistent deployment.

The local secret file, Paddle products and prices, notification destinations,
customers, subscriptions, transactions, and Docker volumes are persistent
system state. Do not delete them when restarting the feature stack.
