# Multi-Tenancy Roadmap: every phase to true multi-tenancy

> Status (2026-12-07): **Phases 0, 1 and 2 done** and pushed to `main`; nothing deployed. Phase 2 has open follow-ups (admin console request). **Phase 3 done 2026-12-08**: the test function is deployed with tenants `alpha` and `beta`, and the exit criteria pass against it and real DynamoDB (records 3.D3–3.D9). Phases 4–10 are not started. **2026-12-07: tables are shared by all tenants, not per tenant** (owner clarification, Phase 3 record 3.8). The Phase 3 preliminary change that implements this is built (Phase 3 record 3.D5); the Phase 1 scope below is kept as originally planned, with notes where it was superseded.
> Core design and rationale: [MULTI_TENANCY_REQUEST.md](MULTI_TENANCY_REQUEST.md).
> Current state and next action: the "Resume here" block in [../WORK_STATE.md](../WORK_STATE.md).
> **Per-phase records** (questions, answers, decisions, resolution): [multi-tenancy/](multi-tenancy/README.md).

## What "true multi-tenancy" means here

One deployed backend serves every Nahoana business. For each tenant, all of
the following hold:

- **Identity:** every request is tied to exactly one tenant by its
  credential (API key or staff session), never by anything the caller types.
- **Data:** a tenant's data can't be read, written, listed, counted or
  leaked into another tenant's responses, logs or emails.
- **Configuration:** store details, tax, language, currency, branding and
  email sender all belong to the tenant, not the deployment.
- **Staff:** a tenant's staff can only ever act in their own tenant, and
  their role is enforced by the backend.
- **Operations:** tenants can be created, suspended, offboarded, migrated,
  observed and measured one at a time, and one tenant can't degrade the
  others.

## Principles

1. **The credential identifies the tenant.** An API key, or a staff session
   issued at login, resolves to one `tenant_id`. Callers never send a
   tenant ID.
2. **Two independent barriers.** All tenants share each table
   (`nh_Orders`), but `tenant_id` is part of every record's key, so a read
   can only address the current tenant's records; **and** every record that
   comes back is checked against the current tenant. A bug in either barrier
   alone can't leak data.
3. **Fail closed.** With no resolved tenant, any database access, setting
   read or email send raises an error. Nothing falls back to a default
   tenant.
4. **Platform operations need a platform credential.** Creating,
   suspending or exporting tenants is never possible with a tenant's own key
   or staff session.
5. **Sweet Vanilla compatibility.** Routes, payloads, token formats, env var
   names and base table names stay compatible with `sw-db-lambda`. The
   `legacy_token_secret` flag is reserved for Sweet Vanilla's migration
   (Phase 10).
6. **Table names** (owner rule, 2026-12-07): every table of the prod Lambda
   starts with `nh_`, every table of the test Lambda with `nh_test_`,
   enforced at startup. Sweet Vanilla's unprefixed tables are unreachable
   from this backend.

## Phase overview

| # | Phase | Goal | Depends on | Record |
|---|---|---|---|---|
| 0 | Seed | Fork of `sw-db-lambda` with Sweet Vanilla defaults removed | — (**done**) | [record](multi-tenancy/PHASE_00_SEED.md) |
| 1 | Tenant foundation | Every request runs as exactly one tenant, with two data barriers | 0 (**done 2026-12-07**) | [record](multi-tenancy/PHASE_01_TENANT_FOUNDATION.md) |
| 2 | Tenant settings and branding | Nothing business-specific comes from env | 1 (**done 2026-12-07**) | [record](multi-tenancy/PHASE_02_SETTINGS_AND_BRANDING.md) |
| 3 | Provisioning and test environment | A tenant can be created reliably on a real Lambda | 1, 2, AWS account decision | [record](multi-tenancy/PHASE_03_PROVISIONING_AND_TEST_ENV.md) |
| 4 | Staff auth for the shared admin console | Staff of tenant A can only act in tenant A, with roles enforced | 1, 3 | [record](multi-tenancy/PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md) |
| 4B | Audit log | Every important action is recorded by the backend, in its own table, in the same transaction | 4 | [record](multi-tenancy/PHASE_04B_AUDIT_LOG.md) |
| 5 | Localization | Tenants outside NB / Canada work correctly | 2 | [record](multi-tenancy/PHASE_05_LOCALIZATION.md) |
| 6 | Observability and noisy-neighbour limits | Every tenant is visible on its own and can't degrade others | 1, 3 | [record](multi-tenancy/PHASE_06_OBSERVABILITY_AND_LIMITS.md) |
| 7 | Tenant lifecycle | Suspend, rotate keys, offboard, export, migrate schemas | 3 | [record](multi-tenancy/PHASE_07_TENANT_LIFECYCLE.md) |
| 8 | Usage metering and billing data | Per-tenant monthly usage is recorded | 1, 7 (platform API) | [record](multi-tenancy/PHASE_08_USAGE_METERING.md) |
| 9 | First production tenant | A real external tenant goes live | Go-live gate below | [record](multi-tenancy/PHASE_09_FIRST_PRODUCTION_TENANT.md) |
| 10 | Sweet Vanilla migration | Sweet Vanilla runs here; `sw-db-lambda` is retired | 9, proven in production | [record](multi-tenancy/PHASE_10_SWEET_VANILLA_MIGRATION.md) |

---

## Phase 0: Seed (done 2026-12-07)

- Repo seeded from `sw-db-lambda` @ `e180593`, with fresh history.
- `build_lambda.sh` requires `--func_name` and refuses Sweet Vanilla's
  functions.
- Sweet Vanilla defaults removed from `src/config/config.py` and the payment
  emails.
- `CLAUDE.md`, `TODO.md`, `PORTING.md` and `WORK_STATE.md` set up for the new
  repo.

**Exit criteria (met):** the seeded tests pass; `/api/health` returns 200;
an unauthenticated call returns 401.

## Phase 1: Tenant foundation (done 2026-12-07)

**As built:** see the [Phase 1 record](multi-tenancy/PHASE_01_TENANT_FOUNDATION.md)
for decisions made while building (D1–D11), the resolution and the test
results. The scope below is the original plan.

**Goal:** every request runs as exactly one tenant, and a tenant's data is
protected by two independent barriers.

**Scope**
- **Tenant context:** new `src/utils/tenant_context.py`. A `ContextVar`
  holds the current tenant; `get_current_tenant()` raises if none is set.
  Async tasks copy the context, so fire-and-forget email sends inherit it.
  Verify each background send.
- **Registry (platform tables)** keep only the environment `TABLE_PREFIX`:
  - `Tenants`: `tenant_id`, `name`, `status`, `settings`,
    `legacy_token_secret` (`table_prefix` and `allow_untagged_records`
    were removed by the Phase 3 preliminary change)
  - `TenantApiKeys`: `key_hash` (SHA-256), `tenant_id`, `scope`, `status`,
    `label`
  - DAOs cached with the existing TTL cache (`src/services/cache.py`)
- **Auth:** `check_api_key()` in `quart_app.py` hashes the key, resolves the
  tenant, and checks that both key and tenant are active. It sets
  `g.api_scope`, `g.tenant` and the context. Remove the single
  `X_API_KEY_ADMIN` / `X_API_KEY_ECOM`. Add `X_API_KEY_PLATFORM` (env, no
  default) for platform routes.
- **Barrier 1, tables per tenant** (superseded: tables are now shared and
  `tenant_id` is in every key, see Phase 3 record 3.D5):
  - rename each model's `table_name` to `base_table_name`
  - add `BaseModel.get_table_name()`, which builds
    `TABLE_PREFIX + tenant.table_prefix + base_table_name`
  - replace the ~25 `.table_name` reads (`base_dao.py`,
    `dynamodb_service.py`, `db_setup.py`, `base_model.py`, scripts)
  - remove the import-time prefixing in `__init_subclass__`
  - `generate_object_id()` uses `base_table_name`, so IDs don't reveal the
    tenant
- **Barrier 2, record stamp:**
  - `BaseModel.to_dict()` / save writes `tenant_id` from the context
    (never from the payload)
  - every `BaseDAO` read path (`get`, `batch_get`, `scan`,
    `find_by_attribute`, `get_by_secondary_key`, `list_page`,
    `list_page_by_gsi`) raises `TenantMismatchError` on a record whose
    `tenant_id` differs from the context's, and logs it as critical
  - a record with no `tenant_id` is rejected too (the
    `allow_untagged_records` exception was removed in Phase 3: a record
    without `tenant_id` can't exist in a table keyed by it)
  - `tenant_id` is never accepted from a request body (`from_dict()`
    ignores it)
- **Tests:** `tests/test_tenant_isolation.py` runs against local DynamoDB,
  in the style of `tests/test_payment_integrity.py`.

**Key files:** `quart_app.py`, `src/models/base_model.py`, every model,
`src/dao/base_dao.py`, `src/services/dynamodb_service.py`,
`src/business_logic/db_setup.py`, new `src/utils/tenant_context.py`,
`src/models/tenant.py`, `src/models/tenant_api_key.py`,
`src/dao/tenant_dao.py`, `src/dao/tenant_api_key_dao.py`.

**Exit criteria**
1. With tenants A and B, every endpoint called with B's key returns `404`
   (or an empty list) for A's records. Analytics excludes A's data.
2. An unknown, revoked or suspended-tenant key returns `401`.
3. A DAO call with no tenant context raises an error and touches no table.
4. A record planted with A's `tenant_id` inside B's table raises
   `TenantMismatchError` when read with B's key. This proves barrier 2
   works on its own.
5. A `tenant_id` sent in a request body is ignored.
6. The seeded tests still pass.

## Phase 2: Tenant settings and branding (done 2026-12-07)

**As built** (details: [Phase 2 record](multi-tenancy/PHASE_02_SETTINGS_AND_BRANDING.md)):
all four exit criteria are covered by `tests/test_tenant_settings.py`
(offline, moto), which passes; the other suites still pass. Differences from
the plan below:
- Settings are typed classes (`TenantSettings` and one class per section,
  `src/models/tenant_settings.py`), read as `current_settings().tax.rate`.
  Required fields raise when missing, optional fields have defaults in
  code, unknown keys are rejected (owner decision 2.6).
- Email sender: own verified sender, **or a shared platform sender**
  (`SES_SHARED_SENDER`) with the tenant's name and Reply-To (owner decision
  2.2). An own sender that isn't verified fails the send rather than falling
  back.
- `ADMIN_URL` stays platform-wide (one shared admin console). The storefront
  origin is a tenant setting (`urls.shop`) falling back to the platform's
  `SHOP_CANONICAL_ORIGIN`.
- FR/EN wording in templates and subjects is unchanged; it moves with
  localization (Phase 5).
- Added during Phase 2 at the owner's request (record 2.D14–2.D20):
  - models are typed classes throughout (no opaque nested dicts); helpers
    live in `src/utils/`, exceptions in `src/exceptions/`
  - every DAO method checks a tenant is set (`TenantNotSetError`), deletes
    are tenant-conditional, and the cache is bounded per tenant and checks
    the owner on every hit (Phase 1 record 1.D13 / 1.D14)
  - per-tenant storefront routes (`settings.api_access`) on top of the
    platform default, with a platform never-allowed list
  - per-tenant cache TTL (`settings.cache`, default 60 s); anything longer
    needs a recorded acceptance of the consequences at onboarding
  - gateway credentials (Helcim, Square) go in SSM Parameter Store, one
    SecureString per tenant and gateway (answer 2.15)
  - every email escapes data values in its HTML; OTP and password-reset
    emails have an HTML body; OTPs and reset codes are no longer logged

**Goal:** nothing business-specific comes from env; each tenant's emails and
calculations use its own settings.

**Scope**
- `get_setting(key)` in `src/config/tenant_settings.py` reads
  `Tenant.settings`. Platform-wide keys stay in `config`: AWS, pagination,
  `MAX_*_TTL_SECONDS`, `ECOM_ALLOWED_ROUTES`, `TABLE_PREFIX`.
- Move these reads to `get_setting()`:
  - store address
  - `STORE_NAME`, `STORE_EMAIL`, `SES_SOURCE_EMAIL`
  - tax rate, `DELIVERY_PRICING`, `DELIVERY_TAXABLE`, `TIP_TAXABLE`
  - order-number prefix
  - `SEND_ORDER_*` email flags
  - `ADMIN_URL` and shop/order-view URLs

  Call sites: `order_logic.py`, `notification_management.py`,
  `email_service.py`, `delivery_management.py`, `address_calc.py`,
  `base_model.py`, `payment_logic.py`, `user_management.py`.
- **Branding:** a `branding` dict (name, logo URL, colours, contact email,
  footer address) is passed to every template in `src/email_template/*`.
  This removes the ~40 hard-coded Sweet Vanilla strings and the subjects in
  `notification_management.py` / `user_management.py`.
- **SES:** each tenant's sender must be a verified SES identity (its domain
  or address). `EmailService` sends from the tenant's sender and refuses an
  unverified or empty one with a logged error, never falling back to
  another tenant's sender.
- **Token keys:** pay-link and order-view tokens are signed with
  `HMAC(master, tenant_id)` (`access_control.py`,
  `pay_link_access_control.py`). A tenant with `legacy_token_secret` signs
  with the raw master secret.
- **Geocoding:** replace the User-Agent `py-sw-online-order`
  (`src/services/address_calc.py:35`) with a platform value (`GEOCODING_USER_AGENT`).

**Exit criteria**
1. A grep finds no tenant-specific value in `config.py` or the templates.
2. Two tenants with different store addresses, tax rates and senders get
   correct, separate order summaries and emails.
3. A token minted for tenant A returns `403` on tenant B.
4. A tenant with no verified sender fails the send, logs it, and leaves the
   order or payment request unaffected.

## Phase 3: Provisioning and test environment

**Goal:** a tenant can be created reliably on a real deployed Lambda.

**Decision first:** same AWS account as Sweet Vanilla, or a separate one
(see Open decisions).

**Scope**
- **Preliminary change (done, record 3.D5):** all tenants share each table;
  `tenant_id` is the partition key of every tenant table and of every
  index, so business-value lookups (discount code, order number,
  transaction number) are per tenant. IDs have a 12-character random part.
  Lists query the tenant's partition instead of scanning. The cache is one
  dictionary per tenant.
- `scripts/provision_tenant.py` (built, record 3.D6) takes `--env-file`,
  `--tenant-id`, `--name` and `--settings <json>`. It:
  - refuses an invalid or reserved tenant ID (`validate_tenant_id()`) and
    `legacy_token_secret`
  - creates the tenant (refused if it exists); for an existing tenant it
    only issues more keys (`--issue-keys`), settings change via
    `scripts/tenant_settings.py`
  - generates admin and ecom keys, writes them once to a git-ignored file
    under `.tenant-keys/` and stores their hashes
  - creates no tables: the shared tables exist once per environment, created
    by `POST /api/platform/setup-db`
- The tenant-key `POST /api/setup-db` route is removed.
- A test Lambda for this repo, with its own `.env.test`, deployed with
  `build_lambda.sh --stage test --func_name <name>`.
- IAM: the prod role is granted `table/nh_*` (and their indexes) with an
  explicit deny on `table/nh_test_*`; the test role only `table/nh_test_*`.
  Neither is ever granted Sweet Vanilla's tables.
- Two test tenants provisioned. The isolation suite runs against the real
  test Lambda.

**Exit criteria:** a fresh tenant is usable end to end (catalogue, order,
payment, pay-link, emails) on the test Lambda within one script run. The
isolation suite passes against real DynamoDB.

## Phase 4: Staff auth for the shared admin console

**Status (2026-12-09):** steps 4.1-4.7 built and tested offline, not deployed (record: `docs/multi-tenancy/PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md`).

**Goal:** one admin console serves every tenant, and staff of tenant A can
only ever act in tenant A, with roles enforced by `nahoana-tenant-db`. `nahoana-tenant-admin`
(`nahoana-tenant-admin`) decides the policy; `nahoana-tenant-db` enforces it
(Phase 4 record 4.4, 4.5-4.13). `nahoana-tenant-admin`'s answers:
`nahoana-tenant-admin/docs/STAFF_AUTH_MULTI_TENANT_REQUEST.md`.

**Scope**
- **Console key** (scope `console`, platform-level, held only by the shared
  admin console). On its own it can call only the login, OTP,
  forgot/reset-password and logout routes, and the public slug lookup.
- **Tenant-aware login:** `POST /api/users/login` takes
  `{tenant_slug, username, password}` (slug from `nahoana-tenant-admin` route
  `/t/<slug>/…`, record 4.2). Forgot-password and reset-password also take
  `tenant_slug`. Username and email are each unique within a tenant.
- **Pre-OTP state is not a session:** when OTP is required, login returns a
  short-lived challenge token that works only on verify-OTP and resend-OTP.
- **Access token:** an opaque bearer token issued after login (and OTP),
  stored hashed in a new sessions table. Sent as `Authorization: Bearer`
  next to `nahoana-tenant-admin` key. **Revalidated on every call, with no caching of
  the session or user reads:** token exists, not revoked or expired, user
  active, tenant active, 4-hour cap holds. **Tenant and role come from the
  backend's own records of that token and user**, never from the request.
- **Lifecycle:** 30-minute token; `POST /api/users/token/refresh` extends the
  same token when within 10 minutes of expiry, never beyond 4 hours from
  login; `POST /api/users/logout` revokes it. Expiry, the cap and revocation
  are enforced by `nahoana-tenant-db` alone.
- **Revocation:** disable, role change, password reset (including forced
  reset) and MFA change end all of a user's sessions.
  `POST /api/users/<id>/revoke-sessions` (ADMIN or SUPER_ADMIN, same tenant,
  target rank no higher than the caller's).
- **OTP:** required when the user's `mfa` is not `none`; always for
  SUPER_ADMIN (email OTP fallback). No remember-device in v1.
- **Login limits, enforced by `nahoana-tenant-db`:** per tenant and username, 5
  failed attempts in 15 minutes lock the account's login for 15 minutes; a
  coarser per-IP limit across tenants; the same limits on verify-OTP,
  forgot-password and reset-password. `X-Client-IP` and `X-Request-Id` from
  `nahoana-tenant-admin` are trusted (record 4.9). The user record carries
  `last_login_at`, `last_failed_login_at`, `failed_login_count`,
  `locked_until`; `POST /api/users/<id>/unlock` (rank rules apply).
- **Roles:** `VIEWER < MANAGER < ADMIN < SUPER_ADMIN`, fixed list. SUPER_ADMIN
  is Nahoana-only (tenants have none); ADMIN is the tenant's top role and
  manages its users. Backend-enforced guards: no granting a role above one's
  own; no acting on a user ranked above oneself; no changing one's own role
  or status; a tenant always keeps one active ADMIN; only a SUPER_ADMIN
  session creates, changes or removes a SUPER_ADMIN account. Bulk user
  create and update apply the same rules per entry.
- **Route → minimum-role table, defined by `nahoana-tenant-admin`** and enforced by the
  backend (replaces the unused `role_required` in
  `src/services/auth_service.py`). `nahoana-tenant-db` publishes its route list for
  `nahoana-tenant-admin` to assign roles to; unlisted routes are refused. A VIEWER may
  write only: advance an order's status along its chain (never to
  `Canceled`, never past the balance gate), and own-account actions. The
  dashboard stats endpoint withholds money fields from VIEWER. Detailed role
  management and record-level permissions: later (record 4.Q6).
- **Tenant endpoints `nahoana-tenant-admin` needs:** public slug lookup
  `GET /api/tenants/public/<slug>` (unknown and suspended answer identically),
  `GET /api/tenants/current`, and `config_version` in the login and OTP
  responses (backlog items from `ADMIN_CONSOLE_TENANT_SETTINGS_REQUEST.md`).
  Writes for a feature the tenant has switched off are refused
  (`FEATURE_DISABLED`).
- **Errors:** the unified response shape (`{message, data}`), plus a
  machine-readable `error_code` (`SESSION_EXPIRED`, `SESSION_REVOKED`,
  `TENANT_SUSPENDED`, `ROLE_FORBIDDEN`, `FEATURE_DISABLED`). Replaces the
  `{"error": …}` of the auth hook (TODO.md: one response structure).
- **First users:** an operator script creates each tenant's first ADMIN and
  any Nahoana SUPER_ADMIN account (no session exists at that point).
- Tenant admin keys stay for scripts and integrations, and are never handed
  to a browser. The audit log is Phase 4B.
- **Out of scope here:** building the shared admin console itself, which is a
  separate repo built after `nahoana-tenant-db` is finalized (record 4.3). This phase
  documents its contract in `API_CONTRACT.md`.

**Exit criteria**
1. A tenant A session can never reach tenant B data, even if a tenant B ID is
   put in the URL.
2. A `VIEWER` session is rejected (`403`) on every write route except the
   ones listed above.
3. Disabling a user, or changing their role, kills their session on the next
   call.
4. `nahoana-tenant-admin` key alone can't reach any data route.
5. Five failed logins lock the account; a revoked, expired or capped token
   gets `401` with its `error_code`.
6. Tests run every route as each role against the route table.

## Phase 4B: Audit log

**Goal:** every important action is recorded by `nahoana-tenant-db` itself, in its
own table, in the same transaction as the action, so an action can't succeed
without its record, and activity that bypasses `nahoana-tenant-admin` is recorded too.

**Scope**
- A separate append-only audit table, keyed by `tenant_id`. Each record
  holds `tenant_id`, `user_id`, the request (ID, client IP, user agent) and
  the payload of the action, with secrets never recorded.
- Written in the same DynamoDB transaction as the action it records.
- Events: authentication, passwords, users, money, orders, access by
  Nahoana staff, tenant changes (list in
  `nahoana-tenant-admin/docs/AUDIT_LOG_BACKEND_REQUEST.md`).
- API, SUPER_ADMIN only: `GET /api/audit/events` and
  `GET /api/audit/events/export`, tenant-scoped by the session, a window of at
  most 30 days. Reading and exporting are themselves recorded.
- Unknown-tenant login attempts: a platform-level table, read with the platform key.
- Retention (400 days, TTL) and volume: decided, see the phase record.

**Status (2026-12-09):** built and tested offline for authentication, passwords, users, payments and audit access; orders, refunds, credit and tenant changes were wired in the handler pass (done 2026-12-14, `AUDIT_COVERAGE_REQUEST.md`).

**Exit criteria:** see `nahoana-tenant-admin/docs/AUDIT_LOG_BACKEND_REQUEST.md`
(acceptance) and the phase record.

## Phase 5: Localization

**Goal:** tenants outside New Brunswick, or outside Canada, are calculated
and emailed correctly.

**Scope**
- Tenant settings gain `locales` (e.g. `["fr-CA", "en-CA"]`), `currency`
  and `timezone`. Order cutoff and date logic use the tenant's time zone.
- **Tax model:** replace the single `NB_TAX_RATE` with a list of named tax
  components per tenant (or per region), for example HST 15%, or GST 5% +
  QST 9.975%, each with taxable rules.
  - The order summary and invoices carry `taxes: [{name, rate, amount}]`
    alongside the existing `tax` total, so existing consumers keep working.
  - This is a versioned `API_CONTRACT.md` change.
- **Emails:** templates are rendered per locale, replacing the hard-coded
  bilingual FR/EN subjects and bodies. A tenant with two locales keeps the
  bilingual layout.
- Currency formatting comes from settings. Units are international (km, m, cm, kg), not configurable (owner, 2026-12-15).

**Exit criteria:** a Québec test tenant gets GST + QST lines and French
emails. An Ontario test tenant gets HST and English-only emails. Sweet
Vanilla-shaped settings reproduce today's output exactly.

## Phase 6: Observability and noisy-neighbour limits

**Goal:** each tenant can be observed on its own, and no tenant can degrade
or hide in another's traffic.

**Scope**
- **Logs:** structured JSON logging with `tenant_id`, `api_scope` and a
  request ID on every line, via a logging filter that reads the tenant
  context. Never log keys, tokens or secrets.
- **Metrics:** per-tenant CloudWatch metrics (Embedded Metric Format) for
  requests, errors, latency, orders, payments and email sends. Alarms for
  error rate, `TenantMismatchError` (any occurrence is critical) and email
  failures.
- **Rate limits** (the login, OTP and password limits are in Phase 4):
  - per-tenant, per-scope fixed-window counter in DynamoDB (one conditional
    update per request); over the limit returns `429` with `Retry-After`
  - limits live in tenant settings, with platform defaults
- **Email caps:** a daily per-tenant send cap, so one tenant can't burn the
  shared SES reputation or quota.
- **Capacity notes:** Lambda concurrency is shared; consider reserved
  concurrency for the platform. Tenant tables use on-demand capacity, so one
  tenant's load doesn't throttle another's tables.

**Exit criteria:** dashboards show traffic per tenant. A load test on tenant
A hits `429` while tenant B's latency stays within its normal range. A
planted mismatch fires the critical alarm.

## Phase 7: Tenant lifecycle

**Goal:** tenants can be suspended, rotated, offboarded and evolved safely,
one at a time or all together.

**Scope**
- **Platform API** `/api/platform/tenants`, platform key only:
  - create (wrapping the provisioning logic)
  - get / list
  - update settings
  - suspend and reactivate (instant through the cache TTL; suspended
    returns `401`)
  - rotate keys (issue new, overlap window, revoke old); until then
    `scripts/tenant_keys.py` (Phase 3 record 3.D7) does it by hand
- **Offboarding:**
  - export the tenant's partition of every shared table to JSON in S3
    (`scripts/export_tenant.py`)
  - mark the tenant `offboarding`
  - after the retention period, delete its records (a query per table on
    its `tenant_id` partition) and keys; the registry row
    is kept as `deleted` for audit
- **Backups:** point-in-time recovery enabled on every shared table when
  it is created. A documented single-tenant restore procedure (restore to a
  new table, copy back one `tenant_id` partition).
- **Schema migrations:** `scripts/migrate_all_tenants.py` applies a named
  migration (new GSI, backfill, attribute rename) to every active tenant's
  tables. It is idempotent, records per-tenant results, and can resume after
  a failure. Existing scripts (`backfill_sort_order.py`,
  `backfill_payment_claims.py`, `seed_from_csv.py`) gain `--tenant` and
  `--all-tenants`.
- **Upstream ports:** each fix ported from `sw-db-lambda` (`PORTING.md`)
  that needs a table change goes through the migration runner.

**Exit criteria:** create, suspend, reactivate, rotate, export and delete
all work on the test Lambda. A new GSI is rolled out to all test tenants by
one runner command and re-running it changes nothing.

## Phase 8: Usage metering and billing data

> **Moved (owner, 2026-12-15): a future release in its own repo and Lambda, which runs its own analysis of the work needed.** Nothing below is built in `nahoana-tenant-db`; this repo only keeps the contract in [the Phase 8 record](multi-tenancy/PHASE_08_USAGE_METERING.md). The scope below is the original idea, kept for reference.

**Goal:** we know what each tenant used each month, so tenants can be
invoiced. Invoicing itself stays outside this backend.

**Scope**
- A platform table `UsageRecords` keyed by `(tenant_id, YYYY-MM)`, with
  atomic counters for orders created, payments recorded (count and volume),
  emails sent and API calls.
- Counters are incremented at existing choke points:
  - `check_api_key()`: API calls
  - `POST /orders/create` and `/preorders/create`: orders
  - `PaymentLogic.create_payment`: payments
  - `EmailService.send_email`: emails

  Increments are fire-and-forget, so a failed increment never fails the
  request.
- `GET /api/platform/usage?month=` with the platform key returns all tenants
  for a month, or one tenant over a range. There's also a CSV export.

**Exit criteria:** a month of test activity reports counts matching the
records actually created per tenant.

## Phase 9: First production tenant

**Goal:** a real external business is live.

**Before this phase: the handler pass (done 2026-12-14)** (review of all API code, every handler ported to one schema and template, `BaseHandler` implemented). Specs: [`new/API_HANDLER_STANDARD.md`](new/API_HANDLER_STANDARD.md), [`new/BASE_HANDLER_SPEC.md`](new/BASE_HANDLER_SPEC.md); work list: [`HANDLER_UPDATE_BACKLOG.md`](HANDLER_UPDATE_BACKLOG.md).

**Scope:** a go-live runbook (`docs/RUNBOOK_TENANT_GO_LIVE.md`) covering:
- prod deploy
- provisioning
- SES identity verification
- the tenant's `nahoana-core-front` shop configured with its ecom key
- staff accounts in the shared admin console
- monitoring and alarms
- support contacts
- a rollback step (suspend the tenant)

**Go-live gate (all required):**
- Phases 1, 2, 3, 4 and 6 complete.
- The suspend and key-rotation parts of Phase 7 complete.
- Phase 5 complete **if** the tenant's tax or language setup differs from
  what Phase 2 settings can express (a single tax rate, the existing
  bilingual templates).
- Phase 8 (now a separate repo, a future release) and the rest of Phase 7 may follow within an agreed window after
  go-live.

**Exit criteria:** the tenant takes real orders and payments for two weeks
with no cross-tenant incident and no `TenantMismatchError`.

## Phase 10: Sweet Vanilla migration

**Goal:** Sweet Vanilla runs on this backend and `sw-db-lambda` is retired.

**Scope** (planned in its own doc when started):
- **Copy** Sweet Vanilla's data into the shared `nh_…` tables,
  stamping `tenant_id` during the copy (it becomes part of every key). Its existing tables can't be reused:
  this backend only addresses `nh_` tables (Phase 10 record, 10.3; confirmed by
  the owner, 10.4). `sw-db-lambda`'s tables stay untouched as the
  rollback.
- `legacy_token_secret` with the same master secrets as `sw-db-lambda`, so
  live pay-links and order links keep working.
- New registry keys for Sweet Vanilla's admin console and storefront, or
  moving them onto the shared console and `nahoana-core-front`.
- `PORTING.md` caught up to `sw-db-lambda`'s head.
- A cut-over plan with a rollback path back to `sw-db-lambda`.

**Exit criteria:** Sweet Vanilla runs on this backend for an agreed period
with no regressions, and `sw-db-lambda` is decommissioned.

---

## Single-tenant leftovers and the phase that removes each

| Leftover in the seeded code | Phase |
|---|---|
| Table names fixed at import (`__init_subclass__`, ~25 `.table_name` reads) | 1 |
| Two global API keys with no tenant | 1 |
| No `tenant_id` on records | 1 |
| Store, tax, delivery, email and URL settings in global `config` | 2 |
| Sweet Vanilla branding in templates and subjects | 2 |
| One SES sender for everyone | 2 |
| One token secret for everyone | 2 |
| Geocoding User-Agent `py-sw-online-order` | 2 |
| `POST /api/setup-db` and scripts are single-tenant | 3 (setup-db removed; one platform setup), 7 (scripts) |
| Staff login has no tenant; roles not enforced by the backend | 4 |
| Single `NB_TAX_RATE`; hard-coded FR/EN; no tenant time zone or currency | 5 |
| Logs and metrics have no tenant; no throttling | 6 |
| No suspend, offboard, export, backup or cross-tenant migration path | 7 |
| No usage data per tenant | 8 |
| `ECOM_ALLOWED_ROUTES` global (same storefront routes for all tenants) | Open decision |

## Open decisions

The full, numbered list of open questions lives in each phase's record
([multi-tenancy/](multi-tenancy/README.md)). This table keeps only the
cross-phase decisions.

| Decision | Needed by | Notes |
|---|---|---|
| ~~Same AWS account as Sweet Vanilla, or separate?~~ **Decided 2026-12-07: same account** (the owner created the prod function there) | Phase 3 | Consequences: shared account limits; IAM must never grant Sweet Vanilla's unprefixed tables before Phase 10; every deployment of this repo must use a non-empty `TABLE_PREFIX` until Phase 1 lands; Phase 10 needs no cross-account copy. |
| ~~Staff login tenant identifier: slug field or subdomain~~ **Decided 2026-12-07: slug in the route** (`/t/<slug>/…`) on one shared domain or sub-domain (Phase 4 record 4.2). Console built in `nahoana-tenant-admin` once the backend work is finalized (4.3). | Phase 4 | |
| Data residency | Phase 3 | Everything is `ca-central-1` today. A tenant needing another region needs a regional deployment. |
| Rate limits and email caps | Phase 6 | Platform defaults, overridable per tenant. |
| Offboarding retention period | Phase 7 | How long exported data and tables are kept before deletion. |
| ~~Per-tenant `ECOM_ALLOWED_ROUTES`~~ **Decided 2026-12-07:** per-tenant allow/deny on top of the platform default (Phase 2 record 2.D17). Feature flags enforced by the backend (2.9) are still to build. | Phase 2 follow-ups | |
