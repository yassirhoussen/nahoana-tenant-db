# Phase 3: Provisioning and test environment

| | |
|---|---|
| Status | **Done 2026-12-08** (exit criteria met on the test function; prod role policy before the first prod deploy) |
| Scope | [Roadmap, Phase 3](../MULTI_TENANCY_ROADMAP.md#phase-3-provisioning-and-test-environment) |
| Previous / next | [Phase 2](PHASE_02_SETTINGS_AND_BRANDING.md) / [Phase 4](PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md) |

## Questions and answers

| # | Date | Question | Answer (owner) |
|---|---|---|---|
| 3.1 | 2026-12-07 | Same AWS account as Sweet Vanilla, or a separate one? | **Same account.** The owner created the prod function `nahoana-tenant-db` in the same account and region as `sw-db-lambda`. Consequence: the effective table prefix must never be empty outside Sweet Vanilla's migration, and IAM must never grant Sweet Vanilla's unprefixed tables. |
| 3.2 | 2026-12-07 | Is there a test function? | **Yes.** The owner created `test-nahoana-tenant-db` with **reserved concurrency 2** (512 MB, 900 s timeout). |
| 3.Q1 → 3.3 | 2026-12-07 | Table naming: environment prefix per Lambda, and the tenant prefix convention? | **Every table of these two Lambdas starts with `nh_test_` (test) or `nh_` (prod)**, i.e. `TABLE_PREFIX=nh_test_` / `nh_`. Tenant prefix `<slug>_` follows: `nh_acme_Orders` (prod), `nh_test_acme_Orders` (test); platform tables `nh_Tenants` / `nh_test_Tenants`. **The tenant-prefix part is superseded by 3.8 (shared tables); the environment prefixes stand.** |
| 3.4 | 2026-12-07 | (Was 3.Q2) IAM: a pattern per Lambda, or one policy per tenant? | **A pattern per Lambda.** Prod role: `table/nh_*` and `table/nh_*/index/*`, with an explicit deny on `nh_test_*`. Test role: `table/nh_test_*` and its indexes only. No IAM change when a tenant is added. Gateway secrets (2.15), when a role needs them: `ssm:GetParameter` on `parameter/nh/<env>/tenants/*` plus `kms:Decrypt`, prod never on `/nh/test/*`. |
| 3.5 | 2026-12-07 | (Was 3.Q3) Function settings? | **Both functions: Python 3.15, 15 min timeout (900 s), 512 MB memory, 512 MB ephemeral storage, reserved concurrency 2.** The build must produce dependencies for Python 3.15 on Lambda's Linux, not the build machine's (3.D3). |
| 3.6 | 2026-12-07 | (Was 3.Q4) Which two test tenants? | **`alpha` and `beta`**: names "Alpha Test Bakery" / "Beta Test Shop". (The prefixes `alpha_` / `beta_` and tables `nh_test_alpha_Orders` are superseded by 3.8: both tenants' records live in `nh_test_Orders` etc., under `tenant_id` `alpha` / `beta`.) |
| 3.7 | 2026-12-07 | (Was 3.Q5) Where do issued plaintext keys go? | **A text file.** The owner configures each consumer with its keys. `provision_tenant.py` writes the keys it issues to a git-ignored local text file (one per environment and tenant, owner-only permissions) instead of only printing them; that file is the handover. Only hashes are stored in DynamoDB. |
| 3.8 | 2026-12-07 | (Owner clarification) Does each tenant get its own tables? | **No. That was never the intent.** All tenants share one set of tables per environment (`nh_test_Orders`, `nh_test_Categories`, …; `nh_Orders` … on prod), and each record belongs to its tenant through `tenant_id`. IDs stay plain (`orders_<random>`, `invoices_<random>`), never tenant-tagged. Supersedes the tenant-prefix half of 3.3 (`nh_acme_Orders`); the environment prefixes `nh_` / `nh_test_` stay. Design: [Preliminary change](#preliminary-change-shared-tables-built-3d5). |

## Open questions

None.

## Preliminary change: shared tables (built, 3.D5)

Status: **built 2026-12-07** (uncommitted until the owner asks); the rest of
Phase 3 (provisioning, deploy) follows. Deviations from the design below are
listed in 3.D5. Owner direction from 3.8, points 1–5 below; the
assessment and design notes are mine, for the owner to confirm.

**Why it must come first:** the code today gives each tenant its own 13 tables
(`nh_test_alpha_Orders`, `nh_test_beta_Orders`, …: 28 tables for alpha and
beta, 132 for 10 tenants on prod). Nothing is deployed or provisioned yet, so
this is the cheapest moment to change the layout.

**Target layout (test Lambda, alpha and beta):** 15 tables whatever the number
of tenants: `nh_test_Tenants`, `nh_test_TenantApiKeys` (platform) and
`nh_test_Categories`, `nh_test_Items`, `nh_test_Discounts`, `nh_test_Clients`,
`nh_test_Orders`, `nh_test_Payments`, `nh_test_Invoices`, `nh_test_Markets`,
`nh_test_Users`, `nh_test_Inquiries`, `nh_test_ClientCreditEntry`,
`nh_test_PayLinkConsumption`, `nh_test_PaymentClaims`, each holding both
tenants' records.

| # | Owner direction | Assessment and design notes |
|---|---|---|
| P1 | **IDs: random part from 6 to 12 characters.** | Agreed. `generate_uuid` produces hex, so 12 hex characters = 48 bits (~2.8 × 10¹⁴ values): about 0.002 expected collisions per million records in one tenant, against ~3 per 10,000 at 6. Format unchanged: `orders_3f9a1c07b2de`. Also makes IDs much harder to guess (CLAUDE.md notes 6-character IDs are guessable). With P2, a cross-tenant overwrite becomes impossible anyway (different keys); P1 covers collisions inside one tenant. Contract note: IDs get longer; consumers must not assume 6 characters (`API_CONTRACT.md` revision when built). |
| P2 | **`tenant_id` part of the primary key of every model; lookups by business values (code, SKU, email, order number, …) go through the tenant.** | Agreed. Design: **partition key `tenant_id`, sort key the model's ID** (`order_id`, `invoice_id`, …). Every read and write then names the tenant in the key, so reading or overwriting another tenant's record is impossible by construction, not just checked; the `tenant_id` check on read (Phase 1) stays as a second barrier. `BaseDAO` adds `tenant_id` to every key from the tenant context, so callers keep passing `{"order_id": …}`. Business-value indexes become **`tenant_id` + value** (e.g. `CodeIndex`: `tenant_id` / `code`), so two tenants can both have `WELCOME10`, the same SKU or the same client email; uniqueness checks (order and invoice numbers) are per tenant. Indexes concerned: `CodeIndex`, `SkuIndex`, `NameIndex`, `EmailIndex`, `UsernameIndex`, `OrderNumberIndex`, `InvoiceNumberIndex`, `TransactionNumberIndex`, `StatusIndex`, `CategoryIndex`, `ClientIdIndex`, `OrderIdIndex`, `InvoiceIdIndex`, `PaymentTypeIndex`, `RefundPaymentIdIndex`. **Exception: platform tables** (`Tenants`, `TenantApiKeys`, later `TenantSlugs`) keep their own keys, because they're read before the tenant is known (an API key is looked up by its hash to find the tenant). Throughput: all of a tenant's records share one partition-key value; DynamoDB splits hot key ranges by sort key, and at 2–10 small tenants this is far below the per-partition limits. No local secondary indexes (they'd cap a tenant at 10 GB). Possible later: AWS-level isolation with `dynamodb:LeadingKeys`, which needs the tenant as partition key, which this design provides. |
| P3 | **A better way to implement lists.** | With P2, a list is a **Query on the tenant's partition** with DynamoDB's own cursor (`LastEvaluatedKey`): it reads only that tenant's records, never the whole table, and `limit` is exact (no more short pages after a filter on a scan). Date-ordered lists (orders, invoices, payments, clients, inquiries) get an index `tenant_id` + `created_at`; status filters an index `tenant_id` + `status#created_at` (or a filter on the date index where the volume is small). Categories and items keep their `sort_order` ordering by reading the tenant's partition and sorting in code (a few hundred rows per tenant). Free-text search (`?q`) still filters in code, but only within the tenant. Exact index list to be fixed per endpoint when built. |
| P4 | **`PaymentClaims`: with `tenant_id` in the key, the cross-tenant clash is gone; same for reads.** | Agreed. Key becomes `tenant_id` + `txn#<number>`: the same Helcim or Square transaction number at two tenants (different merchant accounts) no longer blocks either one, and the atomic claim (`TransactWriteItems`) is unchanged. `PayLinkConsumption` becomes `tenant_id` + `<invoice_id>#<exp>`. Reads of every model are covered by P2. |
| P5 | **Cache as `dict[tenant_id → dict]`**, each tenant's values in its own dictionary. | Agreed. Each tenant's cache is its own dictionary (LRU, with the per-tenant cap from 1.D14), and platform records sit under a separate platform entry. Two tenants' items, discount codes or anything else with the same key can't collide or evict each other, and the whole cache of one tenant can be dropped at once (on suspension or a settings change). The global cap stays: when it's reached, the least recently used tenant's oldest entries go first. Values are still stored and returned as copies; per-tenant TTLs (2.D18) unchanged. |

**Where P2 is implemented (owner question, 2026-12-07): once, not per model.**
Models keep declaring their key and indexes as today (`order_id`, `CodeIndex`
on `code`, …). `BaseModel` derives the physical schema for every
tenant-scoped model: partition key `tenant_id`, sort key the declared ID;
each declared index becomes `tenant_id` + its declared partition attribute
(a declared second attribute such as `status` becomes a filter). The one
declared two-attribute table key (`PayLinkConsumption`: `invoice_id`, `exp`)
gets a generated sort key `<invoice_id>#<exp>` by the same generic rule.
`dynamodb_service` / `BaseDAO` add `tenant_id` from the tenant context to
every get, put condition, delete, batch get and index query, and turn
`scan()` into a query on the tenant's partition, so the ~40 handler
`.scan()` calls and all `{"order_id": …}` keys stay as they are. Code that
bypasses the shared layer moves into it:
- *(Done, 3.D4.)* `PaymentClaimDAO.get_for_transaction` called DynamoDB directly because it
  needs a **strongly consistent read** (a request that just lost the claim
  race must see the winner's claim), and the shared `get` has no such option
  and would serve it from the cache. Fix: a `consistent=True` option on the
  shared get, which also skips the cache.
- *(Done for today's key, 3.D4.)* `PayLinkConsumptionDAO.get_by_composite_key` worked around `BaseDAO.get`
  not handling two-attribute keys. With the generated sort key
  `<invoice_id>#<exp>` it becomes a plain `BaseDAO.get`, and
  `PayLinkConsumption` gets `tenant_id` as partition key like every tenant
  model (owner, 2026-12-07: a consumption record belongs to its tenant).
- `scripts/backfill_payment_claims.py` scans the payments table directly.

**Consumers (owner, 2026-12-07: "the BFF repo will need to account for
that").** What the storefront BFF and the admin console must handle:
- each tenant's own storefront / admin API key, which is what tells the
  backend the tenant (already so since Phase 1);
- IDs 12 characters long instead of 6 (P1): no 6-character assumptions in
  routes, validation or storage;
- nothing for `PayLinkConsumption` or `PaymentClaims`: they're internal to
  the backend and never sent or received; the pay-link calls stay
  `invoice_id` in the URL plus `X-Pay-Link-Token`, with the tenant taken
  from the key.
Listed in `API_CONTRACT.md` with the revision that ships P1/P2. Platform models
(`tenant_scoped = False`) keep their declared keys.

**Shared-throughput risk (owner question, 2026-12-07):** with on-demand
capacity and 2–10 small tenants the DynamoDB risk is low; the real shared
bottleneck is Lambda concurrency (2 reserved, 3.5), where one tenant's
burst or a request stuck up to the 900 s timeout takes slots from every
tenant. To handle in Phase 6: per-tenant rate limits (`429`), shorter
outbound timeouts (geocoding, SES), throttling alarms, consumed capacity
per tenant. DynamoDB specifics: a burst past twice the table's recent peak
can be throttled briefly for all tenants; a throttled index throttles writes
to its table; one tenant's partition is capped at ~1,000 writes/s and
~3,000 reads/s per key range; AWS bills the shared table, so per-tenant cost
needs metering (Phase 8). Whole-tenant reads (analytics) stay inside the
tenant's partition after P3, never the whole table.

**What goes away** (done): `Tenant.table_prefix` and its validation (3.D2, the
reserved `test_`), `Tenant.allow_untagged_records`, per-tenant `setup-db` (tables are created once per
environment, a platform operation), and per-tenant table creation in
`provision_tenant.py` (it only writes the tenant, its keys and its settings).

**Also affected:** the isolation tests (add: two tenants with the same ID, the
same discount code, the same SKU, the same transaction number); Phase 6 (tenants
share table throughput; on-demand capacity); Phase 7 (offboarding deletes a
tenant's partition instead of dropping tables; a point-in-time restore is per
table, so restoring one tenant means copying its partition out of a restored
copy); Phase 10 (Sweet Vanilla's records are copied into the shared tables with
`tenant_id` added, instead of pointing a tenant at its old tables); docs (Phase
1 record, roadmap principles, design doc, `CLAUDE.md`, `WORK_STATE.md`
decision 1).

**Unchanged:** API key → tenant resolution, the tenant context, `tenant_id`
stamping and the read check, tenant settings, human-readable order and invoice
numbers, payloads (`API_CONTRACT.md` changes only for the longer IDs).

## Prerequisites

- Phase 1 done.
- Function state as found 2026-12-07 (both): console default handler, no env vars, role has CloudWatch Logs only. Identifiers are in the git-ignored `.deploy.env`.

## Decisions made while building

| # | Decision | Why |
|---|---|---|
| 3.D1 | Enforced 3.3 in code (2026-12-07): in production, the Lambda refuses to start unless `TABLE_PREFIX` is `nh_` or `nh_test_` (`_check_table_prefix()` in `src/config/config.py`, checked at import). | The AWS account is shared with Sweet Vanilla, whose tables are unprefixed. With this rule no misconfiguration can reach them. A bad deployment fails on cold start instead of serving traffic. |
| 3.D2 | **Superseded by 3.D5** (no tenant prefixes any more; `tenant_id` is validated instead). Was: tenant prefixes are validated (`validate_table_prefix()` in `src/models/tenant.py`, applied by `TenantDAO.create/save`): lowercase letters, digits and `_`, starting with a letter, ending in `_`, 2–21 chars, never empty; `test_` reserved. `get_table_name()` also refuses an empty tenant prefix. | `test_` on the prod Lambda would produce `nh_test_…`, the test Lambda's namespace. An empty prefix would let a tenant's tables collide with the platform tables' naming. |
| 3.D3 | **Done 2026-12-07.** `build_lambda.sh` installed dependencies with the host's `pip3`, which on the build machine (macOS, Python 3.14) fetched macOS wheels. It now targets Lambda: `pip3 install --python-version 3.15 --implementation cp --abi cp315 --platform manylinux2014_<arch> --platform manylinux_2_28_<arch> --only-binary=:all:` (`LAMBDA_PYTHON=3.15` in the script). **Architecture read 2026-12-07 (one read-only `get-function-configuration` per function): both functions are `x86_64`, runtime `python3.15`, 512 MB memory, 900 s timeout, 512 MB ephemeral storage** (matches 3.5). The architecture comes from `--arch`, else from the deploy targets (each must match it and run `python3.15`: one zip goes to all of them), else `x86_64` for a build-only run. Before zipping, every compiled file must be named `*.cpython-315-<arch>-linux-gnu.so` (or `*.abi3.so`, or sit in a bundled `*.libs/` directory) and be an ELF file for that architecture. `requirements-prod.txt` pinned to what resolved: `quart==0.23.1`, `aiohttp==3.14.5`, `mangum==0.22.0`. If a future compiled dependency has no 3.15 Linux wheel, the build fails; fallbacks: pin a release that has one, or build inside `public.ecr.aws/lambda/python:3.15`. | A package built for the wrong Python or OS fails at cold start, or silently falls back to slower pure-Python code (aiohttp, multidict, yarl, frozenlist, propcache, markupsafe ship compiled extensions). |
| 3.D4 | Done 2026-12-07 (owner request, ahead of the rest of the preliminary change): `PaymentClaimDAO` and `PayLinkConsumptionDAO` no longer bypass `BaseDAO`. `BaseDAO.get(key, consistent=False)` and `get_item_by_key(..., consistent=False)` take an optional strongly consistent read (`ConsistentRead=True`), which never reads or writes the cache. `BaseDAO.get` treats a dict holding every attribute of the table's key (one, or HASH + RANGE) as a direct key read. `PaymentClaimDAO.get_for_transaction` = `get(..., consistent=True)`; `PayLinkConsumptionDAO.get_by_composite_key` removed, callers use `PayLinkConsumptionDAO.get({"invoice_id": …, "exp": …})`. | One read path for every table, so the tenant check, the coming tenant key (P2) and the cache rules apply everywhere. Test: `check_consistent_and_composite_get` (`tests/test_typed_models_and_dao.py`). |
| 3.D5 | Done 2026-12-07: the preliminary change (P1–P5). **Schema derived once:** models keep their declared `key_schema` / indexes; `BaseModel.table_key_schema()`, `table_indexes()` and `table_attribute_definitions()` build the physical schema for every `tenant_scoped` model (table key `tenant_id` HASH + declared ID RANGE; each index `tenant_id` HASH + its declared HASH attribute RANGE; a declared index RANGE such as `OrderIdIndex`'s `status` becomes a filter). Platform models keep their declared keys. **Shared layer:** `table_key()` in `dynamodb_service.py` adds the tenant to every get, batch get, put condition and delete; `scan_table` / `scan_by_attribute` / `scan_table_paginated` query the tenant's partition; index queries add `tenant_id`; a pagination cursor from another tenant is refused. `check_tenant_items` refuses any untagged record. **IDs:** `generate_object_id()` 12 hex characters. **Cache:** one LRU dictionary per owner (tenant or `platform`), per-owner and global caps, `clear(owner)`. **Setup:** `setup_all_tables()` creates platform and shared tables once per environment, via `POST /api/platform/setup-db` only. Deviations from the design text: (1) `PayLinkConsumption` declares an explicit `consumption_key` = `<invoice_id>#<exp>` (`PayLinkConsumption.key_for()`) instead of a generic composite-key rule: it was the only two-attribute key, and every table now has exactly one declared key attribute (enforced). (2) `validate_tenant_id()` (`src/utils/tenant_ids.py`, `TenantIdError`): lowercase, 1–31 chars, starts with a letter; `platform` reserved because it's the cache's platform owner. (3) The tenant `POST /api/setup-db` route and `SETUP_COMPLETED` are removed (tables are a platform concern). (4) Unpaginated reads (`scan_table`, `query_by_gsi`) now follow every page instead of returning the first 1 MB. (5) `ClientCreditDAO.get_by_client_id` sorts by `created_at` in code (the index no longer has a date sort key). (6) The date-ordered list indexes from P3 (`tenant_id` + `created_at`) are deferred: lists already read only the tenant's partition; ordering by date is added per endpoint when needed. (7) `generate_uuid()` keeps its 6-character default: it also generates discount codes, which customers type. | One place to change the key layout, inherited by all models; handlers and DAOs keep passing `{"order_id": …}`. Tests: `check_physical_schema`, `check_record_barrier`, `check_same_business_values`, `check_cache_behaviour`, `check_consistent_and_composite_get`. |
| 3.D6 | Done 2026-12-07: `scripts/provision_tenant.py`. **New tenant:** checks the tenant ID (`validate_tenant_id()`), checks that every table of the environment exists (creates none; otherwise points to `POST /api/platform/setup-db`), validates the optional settings file like `tenant_settings.py set` (unknown keys and invalid values refused, missing required fields listed), creates the tenant row atomically (`TenantDAO.create_if_absent`, refused if the ID exists), then issues one admin and one ecom key. **Existing tenant:** refuses `--name` / `--settings` (those change through `scripts/tenant_settings.py`); only `--issue-keys <scopes>` (e.g. a rotation), which keeps earlier keys working. Never sets `legacy_token_secret`, `email.sender_verified` or a cache TTL over 60 s. **Keys:** `TenantApiKeyDAO.new_key()` generates without storing; each key's plaintext is appended to `.tenant-keys/<prod\|test\|local>/<tenant_id>.txt` (from `TABLE_PREFIX`; directory 0700, file 0600, fsynced) **before** its hash is stored, and is never printed. If storing fails, the script names the keys in the file that don't work. **Confirmation:** shows the env file, `ENVIRONMENT`, `TABLE_PREFIX` and region, then asks for the tenant ID to be typed; `--yes` skips it; with no terminal and no `--yes` it refuses. Deviation from the roadmap's "upserts the tenant": create-or-add-keys only, so there is one way to change settings. Also: `scripts/tenant_settings.py` gained `--env-file` (it could only read `.env`, in development), so the next steps the provisioning script prints work against `.env.test`. | Keys are handed over through the file (3.7), so a key whose plaintext was lost must never be stored. The prompt guards against running against the wrong environment from a shell. Test: `tests/test_provision_tenant.py`. |
| 3.D7 | Done 2026-12-07 (owner request): **key rotation**, `scripts/tenant_keys.py --env-file … --tenant <id> list\|issue\|revoke`. `list`: every key of the tenant with its `key_id` (first 12 hex characters of the SHA-256, not secret; `TenantApiKey.key_id`), scope, status, label and dates; never a plaintext. `issue --scopes`: same path as `provision_tenant.py --issue-keys` (plaintext to the keys file before the hash is stored). `revoke --key-id <8+ chars>`: must match exactly one key of **this** tenant; refuses an already revoked key and the tenant's last active key of a scope (unless `--allow-last`); sets `status = revoked` and the new `revoked_at` (`TenantApiKeyDAO.revoke()`); prefixes the key's line in the keys file with `# REVOKED <date>`. `issue` and `revoke` ask for the tenant ID to be typed (`--yes` to skip). Listing reads the whole `TenantApiKeys` table (`TenantApiKeyDAO.list_for_tenant()`; no tenant index, a few rows per tenant). The keys file gained a `key_id` column (format in `scripts/lib/tenant_key_file.py`, shared by both scripts). A revoked key is refused (`401`) at once by new containers; warm containers may accept it for up to the platform cache TTL (60 s). | Rotation without downtime: issue new, switch the consumer, revoke old. Phase 7's platform API replaces this later (7.Q3). Test: `check_rotation` in `tests/test_provision_tenant.py`, including a real request: the revoked key gets `401`, its replacement `200`, another tenant's key untouched. |
| 3.D8 | 2026-12-08: **IAM policy templates** in `deploy/iam/` (placeholders only; account ID, region and sender filled in from `.deploy.env` at apply time): test role `nh_test_*`, prod role `nh_*` with an explicit deny on `nh_test_*`, both with exactly the DynamoDB actions the code calls and `ses:SendEmail` limited to the `SES_SHARED_SENDER` identity (never Sweet Vanilla's sender); plus `operator-test-policy.json` for the local user running the scripts (`nh_test_*` read/write, no `CreateTable`). **Applied by the owner in the console:** test role and operator user 2026-12-08 (test role verified read-only against the template; operator verified by behaviour: `nh_test_*` read/write works, Sweet Vanilla's `Orders` / `Clients` are `AccessDenied`). The owner first gave the operator `AmazonDynamoDBReadOnlyAccess` (all tables, read only); replaced by the scoped policy. Prod role: pending, before the first prod deploy. The local IAM user has no `iam:PutRolePolicy` and no DynamoDB access. Pitfall recorded in `deploy/iam/README.md`: these go on the execution role, not the function's resource-based policy (which only takes `lambda:*` and a `Principal`). A tenant with its own verified sender needs its identity added to both roles' SES statement. | Least privilege in an account shared with Sweet Vanilla. |
| 3.D9 | 2026-12-08: **live checks against the deployed test function and real DynamoDB**, as scripts (not part of the offline suites): `tests/live_isolation_check.py` (alpha vs beta over HTTP: auth, cross-tenant get/list/find/delete, same discount ID and code in both tenants, same client email; reads the raw `nh_test_*` items to see under which `tenant_id` they landed; hard-deletes what it creates) and `tests/live_exit_check.py` (alpha end to end: catalogue, storefront preorder, `X-Order-Token`, invoice, cash deposit, pay-link mint/read/pay/single use, duplicate transaction 409, derived order link, SES emails via the preorder notification and the inquiry email statuses; beta's keys must fail on alpha's order, pay-link and order link; keeps its records, tagged `phase3-exit <run>`). Both refuse to run unless `TABLE_PREFIX` is `nh_test_`. **Three inherited bugs found and fixed** (also in `PORTING.md`): (1) `GET /api/clients/get/by/email\|phone` returned 500 on every match (list treated as one client) → `_pick_client()`, active before merged, then oldest; (2) an item without SKU couldn't be saved (`""` in the `SkuIndex` key) → every write drops an index-only key attribute whose value is `""` (`_prepare_item()`); (3) invoices were numbered `INV-<unix seconds>` (no tenant prefix, same-second duplicates), bypassing `generate_unique_number()` → `generate_invoice_data()` passes `None`. Each has an offline regression test that fails without the fix. Noted, not changed: `POST /api/items/create` answers under `result`, not `data`; part of the TODO.md item "One response structure for every endpoint". | The offline suites can't catch deployment problems (IAM, SES, URLs) or paths they never exercise (an item without SKU). The exit criteria call for real DynamoDB. |

## Onboarding checklist items (from other phases)

- **Cache TTL (Phase 2, 2.D19):** every tenant starts at the 60 s default. If the tenant asks for a longer cache (any TTL over 60 s, or `"container"`), show them `CacheSettings.CONSEQUENCES` (printed by `scripts/tenant_settings.py set`), get their acceptance, and record it with `--accept-cache-risk "<name, email>"`. `provision_tenant.py` must not set a long TTL itself.

## Resolution

**Done 2026-12-08: exit criteria met on the test function.** A fresh
tenant (alpha) is usable end to end on the deployed test function
(`tests/live_exit_check.py`, 30/30), and isolation holds against real
DynamoDB (`tests/live_isolation_check.py`, 4/4). Follow-up before the first
prod deploy (Phase 9): `ENVIRONMENT=production` and reserved concurrency 2 on
the prod function, then the deploy itself (TODO.md). Prod handler, env
secrets and role policy are in place (2026-12-08).

History: done (code, offline-tested): shared tables (3.D4, 3.D5),
Lambda-targeted build (3.D3), `scripts/provision_tenant.py` (3.D6),
`scripts/tenant_keys.py` key rotation (3.D7), IAM templates (3.D8). Done on
AWS: function configuration and env vars (owner), first deploy to the test
function, test role policy, token secrets, `POST /api/platform/setup-db`
(all 15 test tables) (2026-12-08). **Waiting on the owner:** the operator
policy on the local user (needed to run the scripts) and the prod role
policy. Then: provisioning
`alpha` / `beta` with their settings, the isolation suite against real
DynamoDB, and the exit criteria (roadmap).

## Verification

| Date | Check | Result |
|---|---|---|
| 2026-12-07 | Build fix (3.D3): `./build_lambda.sh --deploy false` | Every compiled dependency resolved to a `cp315` `manylinux` x86_64 wheel; 9 compiled files, all `cpython-315-x86_64-linux-gnu`; check passed; zip 3.8 MB |
| 2026-12-07 | Build fix (3.D3), negative test: a scratch copy of the script with the new pip flags removed (the old behaviour) | Rejected: `aiohttp/*.cpython-314-darwin.so` listed, exit 1, no zip produced |
| 2026-12-08 | Test function state (read-only): handler `quart_app.handler`, `python3.15`, `x86_64`; env vars `ENVIRONMENT=production`, `TABLE_PREFIX=nh_test_`, `SES_SHARED_SENDER`, `X_API_KEY_PLATFORM` (set by the owner); **no `ORDER_LINK_TOKEN_SECRET` / `PAY_LINK_TOKEN_SECRET`** (order-view links and pay-links return 500 without them); public function URL (`AuthType NONE`, API key still required). SES: sender verified, production access. Both roles: CloudWatch Logs only. Prod function: console default handler, no env vars (untouched). | Recorded |
| 2026-12-08 | First deploy to the test function (`build_lambda.sh --stage test --approve_prod false`; env vars untouched; prod not deployed) | Deployed. `GET /api/health` → 200; no key → 401; an unknown key → 500, because the key lookup can't read DynamoDB until the role policy is applied (fails closed); expected 401 after 3.D8 is applied |
| 2026-12-08 | Owner added `ORDER_LINK_TOKEN_SECRET` / `PAY_LINK_TOKEN_SECRET` (per-environment masters; tenant keys derived, 2.x `token_keys.py`) to the test function | Present (names checked, values not read) |
| 2026-12-08 | Test role policy applied → unknown API key | `401` (was 500) |
| 2026-12-08 | `POST /api/platform/setup-db` on the test function (platform key, via the function URL) | First call: client timed out at 120 s while the function kept running (creating 15 tables takes ~80 s). Second call: 200, no errors. Third call: all 15 `nh_test_*` tables `skipped` (exist), no errors |
| 2026-12-08 | Operator policy applied → scope check | `nh_test_TenantApiKeys` readable; Sweet Vanilla's `Orders`, `Clients`: `AccessDenied` |
| 2026-12-08 | Provisioning on the test tables: `alpha` ("Alpha Test Bakery"), `beta` ("Beta Test Shop") with `provision_tenant.py`; settings with `tenant_settings.py --env-file .env.test set` (alpha: Moncton, 15 %, prefix AL; beta: Halifax, 14 %, prefix BT) | Both created with an admin and an ecom key (`.tenant-keys/test/`, 0600); `validate`: complete. Against the function: admin key 200 everywhere; ecom key 200 on categories, 403 on staff users |
| 2026-12-08 | `tests/live_isolation_check.py` against the test function | First run: 3/4, `get/by/email` 500 (bug 1, 3.D9). After the fix and redeploy: **4/4 pass**, 5/5 records cleaned up; passed again after the final deploy |
| 2026-12-08 | `tests/live_exit_check.py` as alpha | First runs stopped at bug 2 (item without SKU) and bug 3 (invoice number `INV-1796747679`). After both fixes and redeploy: **30/30 steps pass** — order `AL-261208-29264`, invoice `AL-261208-04429`, total 46.00 (2 × 20.00 + 15 %), deposit 20.00 + pay-link 26.00 → invoice Paid, order confirmation and inquiry emails sent by SES, beta refused on alpha's order, pay-link and order link |
| 2026-12-08 | Offline suites after the three fixes (7 suites) | All pass; each new regression test fails without its fix |
| 2026-12-08 | Prod function after the owner's changes (read-only; secrets compared by hash, never printed) | Handler `quart_app.handler`, `python3.15`, `x86_64`, 512 MB / 900 s / 512 MB ephemeral. Env: `TABLE_PREFIX=nh_`, `SES_SHARED_SENDER`, `X_API_KEY_PLATFORM`, `ORDER_LINK_TOKEN_SECRET`, `PAY_LINK_TOKEN_SECRET` (all three 256 characters and different from test's). Role inline policy `prod_dynamo-ses-db-nahoana-tenant` matches `deploy/iam/prod-role-policy.json` statement for statement. Public function URL (`AuthType NONE`; API key still required). **Missing:** `ENVIRONMENT=production` (without it the app runs as `development`: DynamoDB endpoint `http://localhost:8000`, every request fails, and the `nh_`-only startup guard is skipped) and **reserved concurrency 2** (3.5; test has it, prod has none). Code: still the console placeholder (nothing deployed) |
| 2026-12-07 | `tenant_keys.py` (3.D7), offline against moto, `check_rotation` | Pass: list shows key_ids and no plaintext; issue; both keys work during the overlap; revoked key → `401` and replacement → `200`; keys-file line marked; refusals (already revoked, short prefix, unknown key, another tenant's key); last-key guard and `--allow-last`. All seven suites pass. |
| 2026-12-07 | `provision_tenant.py` (3.D6), offline against moto, `tests/test_provision_tenant.py` | All 6 checks pass: refused before setup-db; new tenant (row, settings, 2 working keys in a 0600 file, only hashes stored, plaintext not printed); existing tenant (changes refused, `--issue-keys` appends and old keys keep working); 8 refusals with nothing written; no terminal and no `--yes` refused; second tenant gets its own file. The other 6 suites still pass. |
| 2026-12-07 | Preliminary change (3.D5), offline against moto: `test_tenant_settings`, `test_tenant_isolation`, `test_payment_integrity`, `test_preorder_client_identity`, `test_typed_models_and_dao`, `test_email_escaping` | All pass |

Exit criteria for the phase: see the roadmap.


> Update 2026-12-13: provisioning from files, `scripts/provision_all.py`, and the field-by-field guide are in `docs/HOWTO/HOWTO_CREATE_TENANT.md`.
