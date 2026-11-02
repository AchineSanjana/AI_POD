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

1. Create Starter, Pro, and Advanced products with monthly and yearly prices,
   and a client-side token. Add the `test_...` token and six `pri_...` price IDs to
   `.env.paddle-sandbox.local`. An optional sandbox API key in this file is for
   catalog management; the Docker services do not receive it, and the browser
   never receives it. The Codex Paddle MCP needs `PADDLE_SANDBOX_API_KEY` in the
   environment of the Codex process when it starts.
2. Under **Checkout > Checkout configuration**, set the sandbox default
   payment link to `https://YOUR-TUNNEL.trycloudflare.com/portal`. Paddle
   requires a default payment link before checkout can open. The sandbox does
   not require website approval.
3. Create a URL notification destination for `transaction.completed`,
   `subscription.updated`, and `subscription.canceled` at
   `https://YOUR-TUNNEL.trycloudflare.com/v1/paddle/webhook`. Put that
   destination's signing secret in `PADDLE_SANDBOX_WEBHOOK_SECRET` in the local
   env file.
4. For an existing local database, apply the Advanced tier migration once:

   ```powershell
   Get-Content billing_service/migrations/001_scale_checkout.sql -Raw | docker compose --env-file .env.paddle-sandbox.local -f compose.paddle-sandbox.yml exec -T db psql -U aipod -d aipod
   ```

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
