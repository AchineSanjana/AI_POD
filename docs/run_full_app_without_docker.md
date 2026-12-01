# Run AI-POD on Windows without Docker

This guide is for a teammate who wants to test the React app, signup, Paddle **sandbox** checkout, plan access, and API keys on their own computer. Sandbox cards do not take real money.

If Paddle.js will not load or checkout stays on confirmation, use
[Paddle local checkout recovery](paddle_local_checkout_recovery.md). Each
computer needs its own reachable webhook destination for full checkout tests.

## 1. Install the tools

Install Git, Python 3.11, Node.js 24, PostgreSQL 16, and `cloudflared`. Make sure `python`, `npm`, and `psql` work in PowerShell. Ask the project owner for the Paddle sandbox values **privately**. Do not put keys, passwords, or signing secrets in WhatsApp or Git.

Open PowerShell in the project folder and run:

```powershell
git pull origin main
py -3.11 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt -r billing_service/requirements.txt
cd frontend
npm install
npm run build
cd ..
```

The build lets the backend serve Paddle's payment-link page and the `/welcome` page. `npm run dev` below gives you the normal development frontend.

## 2. Prepare PostgreSQL

In pgAdmin, create a local user and an empty database named `aipod`. Give that user access to the database. Use a password containing letters and digits so it is simple to place in the database URL.

Apply the current schema from the project folder when setting up, and again after pulling billing updates. Its `CREATE ... IF NOT EXISTS` statements add missing tables and indexes without removing existing rows:

```powershell
psql -h localhost -U aipod -d aipod -f billing_service/schema.sql
```

If this computer already has an AI-POD billing database, keep it. Do not recreate the database or delete its rows. Apply any additional migration files listed in `billing_service/README.md` for its version.

## 3. Fill in `.env`

Copy `.env.example` to `.env` in the project folder. Fill these values with the teammate's **local** database details and the Paddle **sandbox** values:

```text
JWT_SECRET_KEY=<random secret of at least 32 characters>
STORAGE_BACKEND=local
BILLING_DATABASE_URL=postgresql://aipod:<local-password>@localhost:5432/aipod
BILLING_API_URL=http://127.0.0.1:8001
BILLING_INTERNAL_TOKEN=<random secret of at least 32 characters>
BILLING_SIGNING_SECRET=<different random secret of at least 32 characters>
BILLING_PACKAGE_FIRST_KEYS=true
BILLING_ACCESS_ENFORCEMENT=true
PADDLE_ENV=sandbox
PADDLE_SANDBOX_API_KEY=<sandbox server API key>
PADDLE_SANDBOX_CLIENT_TOKEN=<sandbox client token beginning with test_>
PADDLE_SANDBOX_WEBHOOK_SECRET=<signing secret of this computer's notification destination>
PADDLE_SANDBOX_STARTER_MONTH_PRICE_ID=<price ID>
PADDLE_SANDBOX_STARTER_YEAR_PRICE_ID=<price ID>
PADDLE_SANDBOX_GROWTH_MONTH_PRICE_ID=<Pro monthly price ID>
PADDLE_SANDBOX_GROWTH_YEAR_PRICE_ID=<Pro yearly price ID>
PADDLE_SANDBOX_SCALE_MONTH_PRICE_ID=<Advanced monthly price ID>
PADDLE_SANDBOX_SCALE_YEAR_PRICE_ID=<Advanced yearly price ID>
```

Keep `BILLING_INTERNAL_TOKEN` and `BILLING_SIGNING_SECRET` identical for the engine and billing API. The commands below load the same `.env` for both. `.env` is ignored by Git.

## 4. Start the app

Use **three PowerShell terminals**. Keep them open.

**Terminal 1 — billing API (project folder):**

```powershell
.\venv\Scripts\python.exe -m uvicorn billing_service.app:app --host 127.0.0.1 --port 8001 --env-file .env
```

**Terminal 2 — engine and account API (project folder):**

```powershell
.\venv\Scripts\python.exe -m uvicorn src.api.app:app --host 127.0.0.1 --port 8000 --reload
```

**Terminal 3 — React frontend:**

```powershell
cd frontend
npm run dev
```

Open `http://localhost:5173`. The Mobitel demo is at `http://localhost:8000/telco`. Signup and login work locally. Each computer has its own local account file (`config/accounts.local.yaml`) and billing database, so a teammate will need to create their own account.

## 5. Connect Paddle webhooks for full payment testing

Paddle cannot reach `localhost`, so start **two more terminals**:

```powershell
cloudflared tunnel --url http://127.0.0.1:8001
```

```powershell
cloudflared tunnel --url http://127.0.0.1:8000
```

Each command prints a different public `https://...trycloudflare.com` address. In the Paddle **sandbox** dashboard:

1. Under **Events > Notifications**, create a notification destination for this computer. Set its URL to the **billing tunnel** plus `/v1/paddle/webhook`. Select `customer.created`, `customer.updated`, `subscription.created`, `subscription.updated`, `subscription.canceled`, and `transaction.completed`. Copy **this destination's signing secret** into `.env` as `PADDLE_SANDBOX_WEBHOOK_SECRET`, then restart Terminal 1.
2. Under **Checkout > Checkout configuration**, set the default payment link to the **engine tunnel** plus `/static/paddle-payment-link.html`.

Use a separate notification destination and signing secret for each teammate's computer. Do not copy another teammate's notification destination ID or secret: changing its URL would redirect their webhook deliveries to your computer. The default payment link is an account-wide Paddle setting. Coordinate with the project owner before changing it in a shared sandbox account; a separate sandbox account is easier for independent testing. A Quick Tunnel URL can change when restarted. Update the corresponding Paddle URL whenever that happens. Keep the notification destination and its signing secret; only its URL needs updating.

## 6. Check the full flow

1. Open `http://localhost:5173/signup`, create an account, and sign in.
2. Open **Plans & Billing**, choose Starter, Pro, or Advanced, and complete the sandbox checkout. Successful card: `4242 4242 4242 4242`. Use any future expiry and any valid CVC. Declined card: `4000 0000 0000 0002`.
3. After a successful checkout, open `/welcome` or refresh **Plans & Billing**. The plan should show `trialing` after Paddle's signed webhook arrives.
4. Open **API Keys** and claim the key pair. Keys are available only after the verified plan is active or trialing.
5. If the plan stays unconfirmed, check Terminal 1 for a `POST /v1/paddle/webhook` with HTTP `200`, then check delivery status in Paddle **Events > Notifications**. Verify the tunnel URL and webhook signing secret before starting another checkout.

If recommendation results are missing, check that the required model and dataset files are present; see the main [README](../README.md) for the recommendation setup. This local guide changes no team member data and does not require deployment.
