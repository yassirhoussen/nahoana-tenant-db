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
| 10.2 | 2026-12-07 | How does Sweet Vanilla's existing data fit the barriers? | *Superseded by 10.3.* Originally: table prefix `""` to reuse its existing tables, `allow_untagged_records` until a `tenant_id` backfill, `legacy_token_secret` for links already sent. |
| 10.3 | 2026-12-07 | (Consequence of the `nh_` / `nh_test_` table rule, [Phase 3](PHASE_03_PROVISIONING_AND_TEST_ENV.md) 3.3) Can Sweet Vanilla's existing tables still be reused? | **No.** This backend can only address `nh_…` tables, and Sweet Vanilla's are unprefixed. The migration becomes a **copy** of its data into `nh_<sv-prefix>_…` tables, stamping `tenant_id` during the copy. `allow_untagged_records` is then likely unnecessary. `legacy_token_secret` is still needed so links already sent keep working. Confirmed by the owner (10.4). **Updated by Phase 3 3.8 / 3.D5:** the copy goes into the shared `nh_…` tables (no per-tenant tables), with `tenant_id` as part of every key; `allow_untagged_records` no longer exists. |
| 10.4 | 2026-12-07 | (Was 10.Q5) Confirm 10.3: migrate Sweet Vanilla by copying its data into its own `nh_` tables (a cut-over with a freeze window), rather than reusing its existing tables? | **Yes.** The migration is a copy into `nh_<sv-prefix>_…` tables, stamping `tenant_id` during the copy. `sw-db-lambda`'s tables stay untouched and serve as the rollback. (Target is now the shared `nh_…` tables, see 10.3.) |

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
