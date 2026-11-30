# AI-POD customer portal build brief

## Prompt used for implementation

Build a responsive, accessible B2B customer portal inside the existing AI-POD FastAPI repository. The primary user is a company owner integrating a hosted recommendation API. Make the first experience answer three questions quickly: What should I do next? Is my model ready? How do I connect my product? Use the existing account, onboarding, recommendation, and billing usage APIs as the source of truth. Provide real signup/login, one-time secret-key disclosure, a clear integration guide, model status, and observed usage. Show package choices and the planned free trial without implying checkout, trial activation, or payments exist. Never invent a paid state, quota, invoice, or metric. Keep API secrets in memory only, use text-safe DOM updates, accessible form labels and status messages, visible focus states, responsive layouts, and clear empty/error/loading states. Use a calm, precise visual identity: dark ink navigation, warm off-white canvas, strong indigo actions, teal success, generous spacing, and compact data cards. Avoid external dependencies so the page loads from the FastAPI app itself.

## Product constraints

- Accounts and API keys exist; the private key is disclosed once and cannot be recovered.
- Billing usage is opt-in and may return `503` until the billing service is deployed.
- Proposed trial and package terms are hypotheses. Checkout, active trial grants, and paid entitlements are not live.
- Guided CSV upload, validation, confirmation, and training call the existing onboarding APIs with a private API key. Ambiguous field mapping still uses the advanced onboarding page.
- A hosted API subscription grants use of AI-POD's engine; it does not transfer source code.
