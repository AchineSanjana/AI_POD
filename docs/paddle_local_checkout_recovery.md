# Paddle sandbox on a second laptop

The plan cards need the local billing API and Paddle's browser script. A completed
checkout needs a **signed webhook** to reach the billing service before the plan
becomes active. Git and a copied env file do not carry a working public tunnel.

## Check the two failures

From the project folder, run the read-only check (replace `8081` with the port
shown by `docker compose ... ps` if it changed):

```powershell
.\scripts\check_local_paddle.ps1 -EnvFile .env.paddle-feature.local -GatewayPort 8081
```

The script reports the plan API, whether this laptop can fetch Paddle.js, and
whether the sandbox notification destination points to a reachable tunnel. It
does not print API keys or signing secrets.

If the page says **Failed to load Paddle.js - v1**, open
`https://cdn.paddle.com/paddle/v2/paddle.js` in the **same browser on that
laptop**. `v1` is the npm wrapper's internal label; this is Paddle Billing's
v2 script. The browser must be allowed to fetch it directly from Paddle's CDN.
Check a proxy, firewall, DNS filter, or browser extension if it fails. Reload
the page after access works; the Paddle wrapper keeps a failed load in memory
until the page reloads.

## Give each laptop its own webhook destination

The notification destination ID and signing secret in a copied env file belong
to the original laptop. If a second laptop reuses that ID, the startup script
points the **same** Paddle destination to the second laptop's tunnel, and the
first laptop stops receiving confirmations. Keep every destination and its
signing secret; each is part of that laptop's fulfillment setup.

1. Copy `.env.paddle-feature.local` to `.env.paddle-machine.local` on the second
   laptop. This file is Git-ignored. Keep the shared sandbox API key, client
   token, and six price IDs. Give this machine its own gateway port if needed.
2. Start the local containers and a fresh tunnel:

   ```powershell
   docker compose --env-file .env.paddle-machine.local -f compose.paddle-sandbox.yml up -d --build db billing engine gateway
   docker compose --env-file .env.paddle-machine.local -f compose.paddle-sandbox.yml --profile tunnel up -d --force-recreate tunnel
   docker compose --env-file .env.paddle-machine.local -f compose.paddle-sandbox.yml --profile tunnel logs --no-color tunnel
   ```

3. Copy the new `https://...trycloudflare.com` URL from the tunnel log. In the
   **Paddle sandbox** dashboard under **Events > Notifications**, create a new
   active URL notification destination ending in `/v1/paddle/webhook`. Select
   `customer.created`, `customer.updated`, `subscription.created`,
   `subscription.updated`, `subscription.canceled`, and
   `transaction.completed`. Use platform events. Put its new `ntfset_...` ID
   and its signing secret into `.env.paddle-machine.local`.
4. Run `.\scripts\start_local_paddle_billing.ps1`. It now prefers the machine
   file, reuses a healthy tunnel or creates a fresh one, verifies its public
   `/health` response, and
   updates **this machine's** destination. It keeps the gateway's existing
   local port and asks Paddle to replay failed signed notifications for any
   completed checkout still pending locally. The tunnel URL changes after a
   restart, so run the script before another checkout session.
5. Run `check_local_paddle.ps1` again with `-EnvFile
   .env.paddle-machine.local` and the actual gateway port. The webhook line
   should say the destination and signing secret match this computer.

Do not change the sandbox account's default payment link while another teammate
is testing checkout without coordinating with them: it is a shared account
setting. The plan cards themselves do not need a tunnel; the tunnel is needed
for checkout confirmation.

## If checkout is already waiting

Do **not** pay a second time while the first checkout's result is uncertain.
Open **Paddle sandbox > Events > Notifications** and inspect the delivery for
that transaction. A successful delivery to this laptop should return 2xx.
If it failed because the tunnel was unavailable, correct the destination and
run `start_local_paddle_billing.ps1` again. The script requests a replay for
failed `subscription.created` and `transaction.completed` notifications of
completed checkouts. Then refresh the AI_POD status page. The webhook handler
is idempotent, so a repeated delivery does not create a second subscription
row. If the script reports no failed notification, inspect the delivery in
Paddle Events > Notifications and check its status and destination.
