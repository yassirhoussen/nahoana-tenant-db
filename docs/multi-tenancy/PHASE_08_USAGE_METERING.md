# Phase 8: Usage metering and billing data

| | |
|---|---|
| Status | **Moved to a future release, in its own repo and Lambda (owner, 2026-12-15).** Not started; nothing is built here. The repo it goes to runs its own analysis of the work needed before any build. |
| Scope | [Roadmap, Phase 8](../MULTI_TENANCY_ROADMAP.md#phase-8-usage-metering-and-billing-data) |
| Previous / next | [Phase 7](PHASE_07_TENANT_LIFECYCLE.md) / [Phase 9](PHASE_09_FIRST_PRODUCTION_TENANT.md) |

## Questions and answers

| # | Date | Question | Answer (owner) |
|---|---|---|---|
| 8.1 | 2026-12-07 | Is usage metering / billing data in the roadmap? | **Yes.** Invoicing tenants stays outside this backend. |
| 8.2 | 2026-12-15 | Can Phase 8 live in its own Lambda, and does this repo need an API for it? | **Yes, its own Lambda and its own repo, with its own analysis of the work needed.** This repo gets no counters, no hooks in the request path and no usage API. It only keeps the contract below. Listed in [FUTURE_RELEASES.md](../FUTURE_RELEASES.md). |

## What this repo keeps providing (the contract for the metering repo)

Nothing in the request path changes. The metering Lambda reads what already exists:

| Measure | Source | Note |
|---|---|---|
| Orders created | the `Orders` table, by `tenant_id` and `created_at` | Exact; a retry can't double-count. |
| Payments (count, volume), refunds | the `Payments` table (refunds are negative rows) | Exact. |
| Emails sent, failed, capped | CloudWatch metrics `EmailsSent`, `EmailsFailed`, `EmailsCapped` | Namespace `Nahoana/TenantDb`, dimension `TenantId`. Roll up daily into its own table: fine-grained CloudWatch data expires. |
| API calls | CloudWatch metric `Requests` (also `Errors`, `RateLimited`) | Same. |
| Which tenants exist, their status and time zone | the `Tenants` table, or `GET /api/platform/tenants` | The month boundary follows each tenant's `locale.timezone` (5.D9) if 8.Q2 is answered that way. |

This repo's obligations: keep those metric names and dimensions stable (changing one is a breaking change for the metering repo, noted in `API_CONTRACT.md`), keep `tenant_id` and `created_at` on every record, and let the metering Lambda's role have **read-only** access to the shared tables and CloudWatch metrics (a new role policy file under `deploy/iam/` when the repo exists). Usage rows must outlive a deleted tenant, as the platform audit log does.

## Open questions

These move to the metering repo's own analysis. Suggestions from this repo's side are in brackets.

Answer these before or during the phase, then move each one into the table above with its date.

| # | Question |
|---|---|
| 8.Q1 | Which measures matter for billing: orders, payment volume, emails, API calls, or others (e.g. active staff users)? [Start with the first four.] |
| 8.Q2 | Billing period boundaries: calendar month in which time zone? [The tenant's own, or UTC for simpler reconciliation.] |
| 8.Q3 | Who consumes the report, and in which format (CSV, JSON, spreadsheet)? [JSON plus CSV, the owner as the only reader at first.] |
| 8.Q4 | Idempotency, cost and corrections: a retry must not count twice; batching versus one write per call; how refunds and cancellations count. | 

## Prerequisites

- Phases 1 and 7 (platform API), and the metering repo's own analysis and plan.

## Decisions made while building

None here: the roadmap's in-repo design (`UsageRecords` table, counters at `check_api_key()`, order create, `PaymentLogic.create_payment` and `EmailService.send_email`, `GET /api/platform/usage`) is **superseded** by 8.2. The metering repo decides its own design.

## Resolution

Not started; deferred to its own repo (8.2).

## Verification

Not started. Exit criteria: see the roadmap.
