# Phase 10: Sweet Vanilla migration

| | |
|---|---|
| Status | **Not started** |
| Scope | [Roadmap, Phase 10](../MULTI_TENANCY_ROADMAP.md#phase-10-sweet-vanilla-migration) |
| Previous / next | [Phase 9](PHASE_09_FIRST_PRODUCTION_TENANT.md) |

## Questions and answers

| # | Date | Question | Answer (owner) |
|---|---|---|---|
| 10.1 | 2026-12-07 | Will Sweet Vanilla move onto this backend? | **Yes, later, once this backend is proven** (see [Phase 0](PHASE_00_SEED.md), question 0.5). |
| 10.2 | 2026-12-07 | How does Sweet Vanilla's existing data fit the barriers? | Reserved for it: table prefix `""` (its existing tables), `allow_untagged_records` until its rows are backfilled with `tenant_id`, and `legacy_token_secret` so links already sent keep working. |

## Open questions

Answer these before or during the phase, then move each one into the table above with its date.

| # | Question |
|---|---|
| 10.Q1 | When? What counts as "proven" (e.g. N months with external tenants and no incidents)? |
| 10.Q2 | Do Sweet Vanilla's admin console and storefront move to the shared console and `nahoana-core-front` at the same time, or later? |
| 10.Q3 | Rollback plan: how long does `sw-db-lambda` stay available after cut-over? |
| 10.Q4 | The token master secrets must equal `sw-db-lambda`'s. How are they shared without being committed? |

## Prerequisites

- Phase 9 live and stable.
- `PORTING.md` caught up to `sw-db-lambda`'s head.

## Decisions made while building

None yet.

## Resolution

Not started.

## Verification

Not started. Exit criteria: see the roadmap.
