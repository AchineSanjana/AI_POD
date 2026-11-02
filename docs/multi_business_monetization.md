# Multi-business accounts, keys, and usage

## Decision

Keep one company account for its owners and billing. Give each distinct business a separate tenant ID. Each tenant owns its catalog, customer identifiers, event stream, onboarding data, and trained model. A company can issue multiple named public or private API keys for each tenant. A key always resolves to exactly one tenant; clients cannot choose another tenant by sending an ID in a request.

If several websites sell from the same catalog and share customer identity, keep them in one business tenant and issue a named key per site or environment. If their catalogs or customer populations should remain separate, create separate business tenants. Creating another login account is unnecessary for this case and would split billing and administration.

## Package and usage policy

The package belongs to the company billing account, identified internally by its original tenant ID. Usage events continue to carry the business tenant ID for attribution. The billing snapshot resolves that ID to its billing owner, sums usage for the owner and linked businesses, and returns the owner's entitlement with the requested business tenant ID. One trial grant and one package allowance cover the whole company. Creating or rotating keys does not add included usage or restart a trial.

Charge for measured recommendation usage, with an explicit billing cycle to reconcile counts and invoices. A free trial still has a 14-day expiry. The included request and event allowances in the current trial are provisional. Paid checkout and automated usage charges are not implemented. The current usage ledger is observational; it is not a hard, atomic quota counter. Do not invoice or promise a strict usage cap from it.

## Current interface

- `GET /v1/accounts/businesses`: list workspaces for the authenticated company.
- `POST /v1/accounts/businesses`: create an isolated business tenant. In package mode, billing must link it to an activated owner package first.
- `GET /v1/accounts/businesses/{tenant_id}/keys`: list labels, types, dates, and redacted prefixes only.
- `POST /v1/accounts/businesses/{tenant_id}/keys`: create one named public or private key for a business owned by the account. The full value is returned once.
- `DELETE /v1/accounts/businesses/{tenant_id}/keys/{key_id}`: revoke one key without changing the tenant, model, package, or other keys.
- The portal's **Businesses & keys** page exposes these controls. Its business selector scopes integration examples and onboarding checks. The **Usage & plan** page shows pooled company usage.

Apply `billing_service/schema.sql` before deploying the updated billing service: it adds `billing_account_tenants`. The internal `POST /v1/internal/tenants/{tenant_id}/billing-account` endpoint only permits linkage to an existing owner entitlement and rejects reparenting. Signed entitlement reads for a child use the owner's package and pooled usage. Trial activation rejects linked children.

## Production work before charging customers

1. Move account and key records from shared YAML/SSM JSON documents to transactional per-account and per-key storage. Current read-modify-write documents can lose concurrent updates and exceed SSM size limits as keys grow. Keep the secret value encrypted at rest and store a key digest or verifier for authentication where practical. Preserve one-time disclosure in portal responses.
2. Make billing linkage and account workspace creation recoverable as one workflow, with retry/reconciliation of orphaned billing links. Add an audit log for key creation and revocation.
3. Add browser public-key origin restrictions and abuse controls. Public keys identify a business but are visible to visitors; rate limits and event validation still matter.
4. Complete payment provider checkout, verified webhooks, invoice reconciliation, and a chargeable metering contract. Use an atomic quota or spend-cap mechanism if a hard limit is advertised. Define overage behavior and alert thresholds before enabling charges.
5. Verify isolation in a deployed AWS environment with two businesses, distinct catalogs, model artifacts, event streams, and key revocation across API containers. Confirm the billing schema migration and key cache refresh behavior.

The package access switch remains `MONETIZATION_KEY_GATING`. Leave it off until the billing service, storage migration, and end-to-end AWS checks are complete.
