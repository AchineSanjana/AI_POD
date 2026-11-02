# Paddle Sandbox without AWS

This setup runs the AI-POD portal, engine API, billing API, and PostgreSQL on one
computer. A Cloudflare Quick Tunnel gives Paddle an HTTPS URL for a temporary
sandbox test. It is not a permanent deployment: the computer and Docker must
stay running, and restarting the tunnel can change its hostname.

## Start the local stack

1. Start Docker Desktop.
2. Copy `.env.paddle-sandbox.example` to `.env.paddle-sandbox.local` and set
   random values for `POSTGRES_PASSWORD`, `JWT_SECRET_KEY`,
   `BILLING_INTERNAL_TOKEN`, and `BILLING_SIGNING_SECRET`. Each should be at
   least 32 characters. Use URL-safe letters and digits for the database
   password. The local env file is ignored by Git and Docker builds.
3. Run from the repository root:

   ```powershell
   docker compose --env-file .env.paddle-sandbox.local -f compose.paddle-sandbox.yml --profile tunnel up -d --build
   docker compose --env-file .env.paddle-sandbox.local -f compose.paddle-sandbox.yml --profile tunnel logs --tail 30 tunnel
   ```

4. Find the `https://...trycloudflare.com` address in the tunnel logs. The
   portal is at that address plus `/portal`. Locally it is at
   `http://127.0.0.1:8080/portal`. The gateway sends only
   `/v1/paddle/webhook` to the billing API; other requests go to the engine.

## Connect Paddle Sandbox

In your separate [Paddle Sandbox account](https://sandbox-login.paddle.com/signup):

1. The Starter, Pro, and Advanced products, six prices, seven-day trials, and
   country overrides are in [the catalog mapping](paddle_sandbox_catalog.md).
   Their IDs and the client-side token are in `.env.paddle-sandbox.local`.
   The sandbox API key is used only by the server-side billing API to mint
   customer portal sessions; the browser never receives it. The catalog setup
   script `scripts/configure_paddle_sandbox_catalog.ps1` reads the same local
   env file and reuses existing products and prices on a repeat run.
2. The sandbox default payment link points to the public
   `/static/paddle-payment-link.html` page through the HTTPS tunnel. This page
   initializes Paddle.js for transaction links, including payment method
   updates opened from email. Paddle requires an HTTPS default payment link
   before checkout can open. Sandbox accepts the temporary tunnel hostname;
   replace it with your own approved domain before going live.
3. The persistent URL notification destination for `transaction.completed`,
   `subscription.created`, `subscription.updated`, `subscription.canceled`,
   `customer.created`, and `customer.updated` at
   `https://YOUR-CURRENT-TUNNEL.trycloudflare.com/v1/paddle/webhook`
   is registered in the sandbox. Its signing secret is in the ignored local
   env file. If the temporary hostname changes, update this destination URL
   in Paddle and keep the same destination and signing secret.
4. For an existing local database, apply the Advanced tier and fulfillment
   migrations once, without deleting any existing rows:

   ```powershell
   Get-Content billing_service/migrations/001_scale_checkout.sql -Raw | docker compose --env-file .env.paddle-sandbox.local -f compose.paddle-sandbox.yml exec -T db psql -U aipod -d aipod
   Get-Content billing_service/migrations/002_paddle_fulfillment.sql -Raw | docker compose --env-file .env.paddle-sandbox.local -f compose.paddle-sandbox.yml exec -T db psql -U aipod -d aipod
   Get-Content billing_service/migrations/003_enterprise_quotes.sql -Raw | docker compose --env-file .env.paddle-sandbox.local -f compose.paddle-sandbox.yml exec -T db psql -U aipod -d aipod
   ```

   For Enterprise quote requests, also run `scripts/configure_paddle_sandbox_enterprise.ps1`
   and `scripts/initialize_enterprise_operator_token.ps1` from the repository root.
   These set the permanent sandbox product ID and a private operator token in the
   ignored env file. See [the Enterprise flow](enterprise_quote_flow.md).

   Apply the new environment values with:

   ```powershell
   docker compose --env-file .env.paddle-sandbox.local -f compose.paddle-sandbox.yml up -d --force-recreate billing
   ```

5. Sign up in the portal, choose Starter or Growth, and use Paddle's sandbox
   card `4242 4242 4242 4242`, any future expiry, and any valid CVC. Click
   **Check payment status** after the signed webhook arrives. A browser
   checkout completion alone does not activate the package.

If the tunnel hostname changes, update both Paddle URLs before another test.
The local PostgreSQL and application volumes persist across normal container
restarts. Do not use `docker compose down -v` if you want to keep test data.

The temporary `trycloudflare.com` hostname is not your own domain. It is useful
for a sandbox test, but does not fulfill an own-domain checkout-page
requirement. For that requirement or a permanent public deployment, use a
hosting account and a stable HTTPS domain instead of a Quick Tunnel.
