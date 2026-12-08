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
| 3.Q1 → 3.3 | 2026-12-07 | Table naming: environment prefix per Lambda, and the tenant prefix convention? | **Every table of these two Lambdas starts with `nh_test_` (test) or `nh_` (prod)**, i.e. `TABLE_PREFIX=nh_test_` / `nh_`. Tenant prefix `<slug>_` follows: `nh_acme_Orders` (prod), `nh_test_acme_Orders` (test); platform tables `nh_Tenants` / `nh_test_Tenants`. |

## Open questions

Answer these before or during the phase, then move each one into the table above with its date.

| # | Question |
|---|---|
| 3.Q2 | IAM: a pattern per Lambda (prod `table/nh_*`, test `table/nh_test_*`) or one policy per tenant added at provisioning? Note `nh_*` also matches `nh_test_*`, so the prod role needs an explicit deny on `nh_test_*` to keep prod out of test tables. Sweet Vanilla's tables are unprefixed and match neither pattern. Gateway secrets (answer 2.15): whichever role reads them needs `ssm:GetParameter` on `parameter/nh/<env>/tenants/*` and `kms:Decrypt` for its key, the prod role never on `/nh/test/*`. |
| 3.Q3 | Function settings for both functions: Python 3.13 (matching `sw-db-lambda`) or 3.15 as created? Memory and timeout for prod (currently 128 MB / 3 s)? Does prod also get reserved concurrency? |
| 3.Q4 | Which two test tenants (names and prefixes) for the isolation run on real DynamoDB? |
| 3.Q5 | Where are issued plaintext keys handed over and stored (password manager, git-ignored env file)? |

## Prerequisites

- Phase 1 done.
- Function state as found 2026-12-07 (both): console default handler, no env vars, role has CloudWatch Logs only. Identifiers are in the git-ignored `.deploy.env`.

## Decisions made while building

| # | Decision | Why |
|---|---|---|
| 3.D1 | Enforced 3.3 in code (2026-12-07): in production, the Lambda refuses to start unless `TABLE_PREFIX` is `nh_` or `nh_test_` (`_check_table_prefix()` in `src/config/config.py`, checked at import). | The AWS account is shared with Sweet Vanilla, whose tables are unprefixed. With this rule no misconfiguration can reach them. A bad deployment fails on cold start instead of serving traffic. |
| 3.D2 | Tenant prefixes are validated (`validate_table_prefix()` in `src/models/tenant.py`, applied by `TenantDAO.create/save`): lowercase letters, digits and `_`, starting with a letter, ending in `_`, 2–21 chars, never empty; `test_` reserved. `get_table_name()` also refuses an empty tenant prefix. | `test_` on the prod Lambda would produce `nh_test_…`, the test Lambda's namespace. An empty prefix would let a tenant's tables collide with the platform tables' naming. |

## Onboarding checklist items (from other phases)

- **Cache TTL (Phase 2, 2.D19):** every tenant starts at the 60 s default. If the tenant asks for a longer cache (any TTL over 60 s, or `"container"`), show them `CacheSettings.CONSEQUENCES` (printed by `scripts/tenant_settings.py set`), get their acceptance, and record it with `--accept-cache-risk "<name, email>"`. `provision_tenant.py` must not set a long TTL itself.

## Resolution

Not started.

## Verification

Not started. Exit criteria: see the roadmap.
