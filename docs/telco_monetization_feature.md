# Three tier monetization feature branch

Branch: `feature/telco-paddle-monetization`. This branch starts at `main` and
includes Starter, Pro, and Advanced billing alongside the team's React frontend.
There is no Enterprise tier. The Mobitel page at `/telco` is a storefront
demonstration of the recommendation engine. Companies use the existing AI-POD
signup and login pages, then choose a plan at `/dashboard/plans`.

## Local sandbox stack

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

The Paddle sandbox catalog has a seven day trial on each paid price. Use test
card `4242 4242 4242 4242`, any future expiry, and any valid CVC. Access is
granted only after a signed webhook updates the subscription. The success route
is `/welcome`; the Plans page can refresh the mirrored package status. No live
payment is taken.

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
