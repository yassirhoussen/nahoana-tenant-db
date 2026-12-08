# Phase 4: Staff auth for the shared admin console

| | |
|---|---|
| Status | **Not started** |
| Scope | [Roadmap, Phase 4](../MULTI_TENANCY_ROADMAP.md#phase-4-staff-auth-for-the-shared-admin-console) |
| Previous / next | [Phase 3](PHASE_03_PROVISIONING_AND_TEST_ENV.md) / [Phase 5](PHASE_05_LOCALIZATION.md) |

## Questions and answers

| # | Date | Question | Answer (owner) |
|---|---|---|---|
| 4.1 | 2026-12-07 | How will tenant staff use the admin side? | **One shared admin console for all tenants.** Staff log in to a tenant and get a tenant-scoped staff session; roles are enforced by the backend. |
| 4.2 | 2026-12-07 | (Was 4.Q1, via 2.Q8) How does a staff member choose their tenant at login? | **A slug in the route, on one given domain or sub-domain** shared by all tenants: `https://<console host>/t/<slug>/…`. No per-tenant subdomains (no per-tenant DNS or console routing). The login takes the slug from the route, plus email and password. |
| 4.3 | 2026-12-07 | (Was 4.Q4, via 2.Q8) Which repo builds the shared admin console, and when? | **`nahoana-tenant-admin`, once all the backend (`nahoana-tenant-db`) work is finalized.** Not in parallel with the backend phases. Note: the console's settings request says "now"; this answer supersedes it. |

## Open questions

Answer these before or during the phase, then move each one into the table above with its date.

| # | Question |
|---|---|
| 4.Q2 | Staff session lifetime and refresh; is the existing OTP step kept for every login? |
| 4.Q3 | Can one person be staff of several tenants (one account per tenant, or one account linked to several)? |
| 4.Q5 | The route → minimum role table: start from today's console role rules, or define anew? |

## Prerequisites

- Phases 1 and 3.

## Decisions made while building

None yet.

## Resolution

Not started.

## Verification

Not started. Exit criteria: see the roadmap.
