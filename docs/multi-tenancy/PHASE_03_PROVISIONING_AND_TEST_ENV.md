# Phase 3: Provisioning and test environment

| | |
|---|---|
| Status | **Not started** |
| Scope | [Roadmap, Phase 3](../MULTI_TENANCY_ROADMAP.md#phase-3-provisioning-and-test-environment) |
| Previous / next | [Phase 2](PHASE_02_SETTINGS_AND_BRANDING.md) / [Phase 4](PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md) |

## Questions and answers

| # | Date | Question | Answer (owner) |
|---|---|---|---|
| 3.1 | 2026-12-07 | Same AWS account as Sweet Vanilla, or a separate one? | **Same account.** The owner created the prod function `nahoana-tenant-db` in the same account and region as `sw-db-lambda`. Consequence: the effective table prefix must never be empty outside Sweet Vanilla's migration, and IAM must never grant Sweet Vanilla's unprefixed tables. |
| 3.2 | 2026-12-07 | Is there a test function? | **Yes.** The owner created `test-nahoana-tenant-db` with **reserved concurrency 2** (512 MB, 900 s timeout). |

## Open questions

Answer these before or during the phase, then move each one into the table above with its date.

| # | Question |
|---|---|
| 3.Q1 | Table-prefix convention for tenants: `<slug>_` (e.g. `acme_`)? And the environment `TABLE_PREFIX` for prod (empty) versus test (`test_`)? |
| 3.Q2 | IAM: one policy per tenant prefix added at provisioning, or one policy covering a reserved naming pattern (e.g. `table/t_*`)? Must exclude Sweet Vanilla's unprefixed tables either way. |
| 3.Q3 | Function settings for both functions: Python 3.13 (matching `sw-db-lambda`) or 3.15 as created? Memory and timeout for prod (currently 128 MB / 3 s)? Does prod also get reserved concurrency? |
| 3.Q4 | Which two test tenants (names and prefixes) for the isolation run on real DynamoDB? |
| 3.Q5 | Where are issued plaintext keys handed over and stored (password manager, git-ignored env file)? |

## Prerequisites

- Phase 1 done.
- Function state as found 2026-12-07 (both): console default handler, no env vars, role has CloudWatch Logs only. Identifiers are in the git-ignored `.deploy.env`.

## Decisions made while building

None yet.

## Resolution

Not started.

## Verification

Not started. Exit criteria: see the roadmap.
