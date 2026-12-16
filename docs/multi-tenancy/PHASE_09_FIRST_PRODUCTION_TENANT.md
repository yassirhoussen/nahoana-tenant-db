# Phase 9: First production tenant

| | |
|---|---|
| Status | **Not started** |
| Scope | [Roadmap, Phase 9](../MULTI_TENANCY_ROADMAP.md#phase-9-first-production-tenant) |
| Previous / next | [Phase 8](PHASE_08_USAGE_METERING.md) / [Phase 10](PHASE_10_SWEET_VANILLA_MIGRATION.md) |

## Questions and answers

None yet.

## Open questions

Answer these before or during the phase, then move each one into the table above with its date.

| # | Question |
|---|---|
| 9.Q1 | Who is the first external tenant, and when do they need to go live? |
| 9.Q2 | Does their tax and language setup need Phase 5 before go-live (see the gate in the roadmap)? |
| 9.Q3 | Support model: who do their staff contact, and what are the response expectations? |
| 9.Q4 | Their storefront: a `nahoana-core-front` shop deployed by whom? |

## Prerequisites

- The configuration checklist: [`../PROD_GO_LIVE_CONFIGURATION.md`](../PROD_GO_LIVE_CONFIGURATION.md) (every Lambda, environment, IAM, DynamoDB, SES and CloudWatch change, with the state read from prod on 2026-12-14).

- The go-live gate in the roadmap: Phases 1, 2, 3, 4 and 6, plus suspend and key rotation from Phase 7.
- **The handler pass** (done 2026-12-14; owner, 2026-12-09; proposed to run before this phase, decision S4): review all API code and port every handler to one schema and template, including the `BaseHandler`. Specs: [`../new/API_HANDLER_STANDARD.md`](../new/API_HANDLER_STANDARD.md), [`../new/BASE_HANDLER_SPEC.md`](../new/BASE_HANDLER_SPEC.md); work list: [`../HANDLER_UPDATE_BACKLOG.md`](../HANDLER_UPDATE_BACKLOG.md). The first external tenant should never see the old routes.

## Decisions made while building

None yet.

## Resolution

Not started.

## Verification

Not started. Exit criteria: see the roadmap.
