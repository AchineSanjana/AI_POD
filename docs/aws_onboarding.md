# AWS onboarding deployment

The company portal uses the engine API for signup, CSV upload, field review, training, and recommendations. In `STORAGE_BACKEND=s3` mode, uploads now go to `data/raw/<tenant>_raw.csv`, confirmed tenant configuration goes to `config/tenants/<tenant>.yaml`, training status goes to `status/<tenant>.json`, and models go to `models/<tenant>/final_model.joblib` in the configured S3 bucket and prefix. Tenant configuration is reloaded from S3 at most 15 seconds after another API process changes it; the process that confirms it invalidates its cache immediately. Container restarts do not erase these objects.

## Deploy requirements

1. Use a private S3 bucket with encryption, versioning, and access logs. Set `STORAGE_BACKEND=s3`, `STORAGE_S3_BUCKET`, `AWS_REGION` (or `AWS_DEFAULT_REGION`), and optionally `STORAGE_S3_PREFIX` on the API container.
2. Give its IAM role `s3:ListBucket` on the bucket, scoped to the configured prefix, and `s3:GetObject`/`s3:PutObject` on `data/raw/*`, `config/tenants/*`, `status/*`, `models/*`, and `data/processed/*` under that prefix. Model and raw-data objects must not be public.
3. Provision the existing tenant-key and account SSM SecureString parameters (or Secrets Manager secrets) and the matching IAM read/write permissions. Set a unique `JWT_SECRET_KEY`. Do not use the predictable demo keys in deployed mode.
   Legacy `/v1/onboard/keys`, `/register-key`, and `/issue-keys` endpoints are disabled in S3/production mode; use `/v1/accounts/signup` for company registration.
4. Deploy this API image to the existing EC2 container using the normal release process. Keep **one API process and one active container** for onboarding training. The built-in training runner is a daemon thread; on API startup it resumes S3 jobs left `queued` or `running` by a previous process. This recovery does not coordinate multiple replicas. Use a dedicated shared job queue and worker before scaling API replicas or accepting large training jobs.
5. Smoke-test with a new test company: create account, upload a small CSV, validate and confirm fields, start training, poll status until complete, then request recommendations with its key. Restart the container after confirming a tenant and verify status/configuration remain available. Test an interrupted training job during a maintenance window.

The AWS account must have valid credentials to perform the release. The repository change and mocked S3 integration test do not prove that the current live container was redeployed. The API accepts CSV uploads up to 10 MB; larger onboarding requires a separate direct-to-S3 upload flow. The current account/key records are stored in shared SSM/Secrets Manager documents and need concurrency protection before high-volume self-service signups.
