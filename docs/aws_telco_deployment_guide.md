# AWS Deployment Guide: AI_POD (Telco Demo, Auth, Promotions, Similar Items & Paddle Billing)

**Scope:** Step-by-step production/sandbox deployment on AWS (`ap-south-1`) focused on the **Telco (`telco_default`)** demo, authentication, catalog promotions, similar items, and Paddle Sandbox billing.

---

## Architecture Overview

```mermaid
flowchart LR
    User["Browser / Telco Storefront"] -->|"HTTPS (443)"| Proxy["HTTPS Reverse Proxy (ALB / Nginx + SSL)"]
    Paddle["Paddle Sandbox Webhooks"] -->|"HTTPS POST /v1/paddle/webhook"| Proxy

    Proxy -->|"POST /v1/paddle/webhook"| Billing["Billing Container (:8001)\nbilling_service/Dockerfile.api"]
    Proxy -->|"All other routes (/, /telco, /v1/*)"| Engine["Engine + React SPA Container (:8000)\nDockerfile"]

    Engine -->|"Internal HTTP (:8001)"| Billing
    Billing -->|"PostgreSQL (:5432)"| PG["PostgreSQL 16 (RDS or Container)"]
    Engine -->|"Catalog, Models, Telemetry"| S3["Amazon S3\nai-pod-storage-772325758824"]
    Engine -->|"Accounts & API Keys"| SSM["AWS SSM Parameter Store\n/ai_pod/accounts & /ai_pod/tenants_auth"]
```

---

## Step 1: Prepare AWS Infrastructure (One-Time Setup)

### 1.1. S3 Bucket (`ai-pod-storage-772325758824`)
Ensure the S3 bucket exists in `ap-south-1` with **Block Public Access** enabled.

### 1.2. Upload Only Telco Demo Data to S3
Since only the `telco_default` demo needs to be deployed, upload only its catalog (including active promotions), processed data, trained model artifacts, and status file:

```bash
aws s3 sync data/catalog/telco_default/ s3://ai-pod-storage-772325758824/data/catalog/telco_default/ --region ap-south-1
aws s3 sync data/processed/telco_default/ s3://ai-pod-storage-772325758824/data/processed/telco_default/ --region ap-south-1
aws s3 sync models/telco_default/ s3://ai-pod-storage-772325758824/models/telco_default/ --region ap-south-1
aws s3 cp status/telco_default.json s3://ai-pod-storage-772325758824/status/telco_default.json --region ap-south-1
```

*(If `data/processed/telco_default/` is empty locally and you rely on the root fallback files, also upload `data/processed/customers.csv`, `data/processed/products.csv`, `data/processed/interactions.csv`, and `models/final_model.joblib` to the corresponding `s3://ai-pod-storage-772325758824/` paths.)*

### 1.3. Create / Verify ECR Repositories
Two container images are required (`Dockerfile` for Engine + React SPA, and `billing_service/Dockerfile.api` for the private Billing API):

```bash
aws ecr create-repository --repository-name ai-pod-api --region ap-south-1
aws ecr create-repository --repository-name ai-pod-billing --region ap-south-1
```

*(Skip any repository that already exists.)*

### 1.4. Verify EC2 IAM Instance Profile (`ai-pod-ec2-role`)
Attach the following IAM policy to the EC2 instance's role so it can read/write S3 and SSM Parameter Store:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AllowS3BucketAccess",
      "Effect": "Allow",
      "Action": [
        "s3:GetObject",
        "s3:PutObject",
        "s3:ListBucket"
      ],
      "Resource": [
        "arn:aws:s3:::ai-pod-storage-772325758824",
        "arn:aws:s3:::ai-pod-storage-772325758824/*"
      ]
    },
    {
      "Sid": "AllowSSMParameterAccess",
      "Effect": "Allow",
      "Action": [
        "ssm:GetParameter",
        "ssm:GetParameters",
        "ssm:GetParametersByPath",
        "ssm:PutParameter"
      ],
      "Resource": [
        "arn:aws:ssm:ap-south-1:772325758824:parameter/ai_pod/*"
      ]
    }
  ]
}
```

### 1.5. Initialize AWS SSM Parameter Store (Accounts & Telco Keys)
> **Important Production Auth Rule:** In `src/api/auth.py`, when `ENV=production` or `AI_POD_ENV=production`, any key ending in **`-xxxx`** (such as `pk-telco-xxxx` or `sk-telco-xxxx`) is **rejected with `401 Unauthorized`**.

Generate a real 32-hex-character key pair for `telco_default` (for example with `python -c "import secrets; print(secrets.token_hex(16))"`) and store only the required accounts (`mobitel@telco.com`, `admin@gmail.com`) and the real `telco_default` keys in SSM:

```bash
# 1. Initialize /ai_pod/accounts (copy acc_mobitel01 and acc_admin01 JSON entries)
aws ssm put-parameter \
  --name "/ai_pod/accounts" \
  --type "SecureString" \
  --region ap-south-1 \
  --overwrite \
  --value '{"accounts": { ... }}'

# 2. Initialize /ai_pod/tenants_auth with real pk-telco-<hex> and sk-telco-<hex> keys (NOT -xxxx)
aws ssm put-parameter \
  --name "/ai_pod/tenants_auth" \
  --type "SecureString" \
  --region ap-south-1 \
  --overwrite \
  --value '{"tenants_auth": {"sk-telco-<hex>": {"tenant_id": "telco_default", "key_type": "private", "created_at": "2026-12-04T00:00:00Z"}, "pk-telco-<hex>": {"tenant_id": "telco_default", "key_type": "public", "created_at": "2026-12-04T00:00:00Z"}}}'
```

### 1.6. PostgreSQL 16 Database (for Paddle Billing)
- **Option A (Recommended):** Provision an **Amazon RDS for PostgreSQL 16** instance in the same VPC as the EC2 host (allow inbound TCP `5432` from the EC2 security group), then create user `aipod` and database `aipod`.
- **Option B (Single-EC2 Docker):** Run `postgres:16-alpine` as a service in Docker Compose on EC2 with a persistent volume (matching `compose.paddle-sandbox.yml`).

---

## Step 2: Build & Push Both Docker Images (Local Machine)

1. Confirm `frontend/src/api/client.js` uses a relative API base URL (`import.meta.env.VITE_API_URL || '/v1'`).
2. `Dockerfile` is multi-stage—it compiles `frontend/dist` inside Docker and copies `src/`, `config/`, `scripts/`, `static/` (including `static/slt_mobitel_logo.png`), and `demo/` (including `demo/telco_portal.html`).

3. Authenticate Docker to ECR:
   ```powershell
   aws ecr get-login-password --region ap-south-1 | docker login --username AWS --password-stdin 772325758824.dkr.ecr.ap-south-1.amazonaws.com
   ```

4. Build and push the Engine + Frontend image (`ai-pod-api`):
   ```powershell
   docker build --platform linux/amd64 -t 772325758824.dkr.ecr.ap-south-1.amazonaws.com/ai-pod-api:latest .
   docker push 772325758824.dkr.ecr.ap-south-1.amazonaws.com/ai-pod-api:latest
   ```

5. Build and push the Billing API image (`ai-pod-billing`):
   ```powershell
   docker build --platform linux/amd64 -f billing_service/Dockerfile.api -t 772325758824.dkr.ecr.ap-south-1.amazonaws.com/ai-pod-billing:latest .
   docker push 772325758824.dkr.ecr.ap-south-1.amazonaws.com/ai-pod-billing:latest
   ```

---

## Step 3: Set Up EC2 Host, Database Schema & Containers

SSH into your EC2 instance (`ssh -i /path/to/key.pem ubuntu@<EC2_PUBLIC_IP_OR_DNS>`):

### 3.1. Apply the Billing Schema (One-Time)
```bash
psql "postgresql://aipod:<DB_PASSWORD>@<RDS_ENDPOINT_OR_LOCALHOST>:5432/aipod" -f billing_service/schema.sql
```

### 3.2. Create `.env.prod` on EC2
Create `/home/ubuntu/ai_pod/.env.prod` (keep this file strictly off Git):

```ini
ENV=production
AI_POD_ENV=production
STORAGE_BACKEND=s3
STORAGE_S3_BUCKET=ai-pod-storage-772325758824
AWS_REGION=ap-south-1
AWS_DEFAULT_REGION=ap-south-1
TENANTS_AUTH_PARAM_NAME=/ai_pod/tenants_auth
ACCOUNTS_SSM_PARAM=/ai_pod/accounts

JWT_SECRET_KEY=<32+_char_random_secret>
ENFORCE_EMAIL_VERIFICATION=true
SMTP_HOST=<your_smtp_host_e.g._email-smtp.ap-south-1.amazonaws.com>
SMTP_PORT=587
SMTP_USER=<smtp_user>
SMTP_PASS=<smtp_pass>
SMTP_FROM=<verified_sender_email>

# Billing & Paddle Sandbox
BILLING_DATABASE_URL=postgresql://aipod:<DB_PASSWORD>@<RDS_HOST>:5432/aipod
BILLING_API_URL=http://billing:8001
BILLING_INTERNAL_TOKEN=<32+_char_random_secret>
BILLING_SIGNING_SECRET=<different_32+_char_random_secret>
BILLING_PACKAGE_FIRST_KEYS=true
BILLING_ACCESS_ENFORCEMENT=true

PADDLE_ENV=sandbox
PADDLE_SANDBOX_API_KEY=<from_env.paddle-feature.local>
PADDLE_SANDBOX_CLIENT_TOKEN=<from_env.paddle-feature.local>
PADDLE_SANDBOX_WEBHOOK_SECRET=<from_env.paddle-feature.local>
PADDLE_SANDBOX_STARTER_MONTH_PRICE_ID=pri_01m6e8ydpvhtw5k4rz2n3rj7v0
PADDLE_SANDBOX_STARTER_YEAR_PRICE_ID=pri_01m6e8ye14s15a319jbxvmcsx5
PADDLE_SANDBOX_GROWTH_MONTH_PRICE_ID=pri_01m6e8z6ct1b51tkdkp6a0dyew
PADDLE_SANDBOX_GROWTH_YEAR_PRICE_ID=pri_01m6e8z6nqm7k7rcsbythtwt1c
PADDLE_SANDBOX_SCALE_MONTH_PRICE_ID=pri_01m6e8z78nrje6aks8nn6770v3
PADDLE_SANDBOX_SCALE_YEAR_PRICE_ID=pri_01m6e8z7hy9vjfv5kzxenhnmtx

CORS_ORIGINS=https://<YOUR_DOMAIN>
```

### 3.3. Create `nginx.conf` and `compose.prod.yml` on EC2
Copy `deploy/paddle-sandbox/nginx.conf` to `/home/ubuntu/ai_pod/nginx.conf` so `POST /v1/paddle/webhook` routes to `billing:8001` and all other traffic routes to `engine:8000`:

```nginx
server {
    listen 80;
    server_name _;

    location = /v1/paddle/webhook {
        proxy_pass http://billing:8001;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }

    location / {
        proxy_pass http://engine:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }
}
```

Create `/home/ubuntu/ai_pod/compose.prod.yml`:

```yaml
services:
  billing:
    image: 772325758824.dkr.ecr.ap-south-1.amazonaws.com/ai-pod-billing:latest
    env_file: .env.prod
    restart: unless-stopped

  engine:
    image: 772325758824.dkr.ecr.ap-south-1.amazonaws.com/ai-pod-api:latest
    env_file: .env.prod
    depends_on:
      - billing
    restart: unless-stopped

  gateway:
    image: nginx:1.27-alpine
    volumes:
      - ./nginx.conf:/etc/nginx/conf.d/default.conf:ro
    ports:
      - "80:80"
    depends_on:
      - engine
      - billing
    restart: unless-stopped
```

### 3.4. Pull & Start the Containers on EC2
```bash
aws ecr get-login-password --region ap-south-1 | docker login --username AWS --password-stdin 772325758824.dkr.ecr.ap-south-1.amazonaws.com
docker compose -f compose.prod.yml pull
docker compose -f compose.prod.yml up -d
```

---

## Step 4: Enable HTTPS & Connect Paddle Sandbox

Paddle requires **HTTPS** for webhook delivery and payment-link redirects (plain `http://` on an EC2 IP will not work for webhooks).

1. **Attach a Domain + SSL Certificate:**
   - Point your domain (e.g., `api.yourdomain.com`) to an **AWS Application Load Balancer (ALB)** with an **ACM SSL certificate** (forwarding HTTPS `443` → EC2 port `80`), **or** terminate TLS directly on EC2 using Certbot / Caddy.
   - Ensure the EC2 security group allows inbound HTTPS (`443`) / HTTP (`80` from ALB) and outbound HTTPS (`443`) to S3, SSM, and `sandbox-api.paddle.com`.

2. **Update Paddle Sandbox Dashboard (`https://sandbox-vendors.paddle.com`):**
   - **Developer Tools > Notifications:** Set destination `ntfset_01m8k6ee4hxs8hs6y9mkdsyvyg` (matching `PADDLE_SANDBOX_WEBHOOK_SECRET` in `.env.prod`) to:
     ```text
     https://<YOUR_DOMAIN>/v1/paddle/webhook
     ```
   - **Checkout > Checkout configuration:** Set the default payment link to:
     ```text
     https://<YOUR_DOMAIN>/static/paddle-payment-link.html
     ```

---

## Step 5: Connect the Telco Demo & Verify Live

1. **Configure the Telco Demo Public Key:**
   Open `https://<YOUR_DOMAIN>/telco`, click **⚙️ Settings**, paste your production `pk-telco-<hex>` public key from SSM (not `pk-telco-xxxx`), and click **Apply Live**.
   *(This persists to `config/demo_saved_keys.json` inside the container; mount a persistent volume for `/app/config/demo_saved_keys.json` or update the default key if you recreate containers frequently.)*

2. **End-to-End Verification Checklist:**
   - **Health:** `https://<YOUR_DOMAIN>/health` returns `200 OK`.
   - **Telco Demo & Logo:** `https://<YOUR_DOMAIN>/telco` renders the SLT-MOBITEL logo (`/static/slt_mobitel_logo.png`), personalized recommendations, active promotions (`% off` badges), and Similar Services (`AIPod.getSimilar()` / `AIPod.compare()`).
   - **Auth & Billing Flow:** Open `https://<YOUR_DOMAIN>/signup`, create a test company, verify the 6-digit email code via SMTP, choose a plan on `/dashboard/plans`, complete Paddle Sandbox checkout with test card `4242 4242 4242 4242`, confirm `/welcome` activates `trialing` automatically, and claim API keys under **API Keys**.
