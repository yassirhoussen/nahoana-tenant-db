# WORK_STATE

## Resume here

**Update (2026-12-16, later):** inventory management built (tenant flag `features.inventory`, `settings.inventory`, ledger table `StockMovements`, order sync, routes, contract 7.39; `docs/INVENTORY_MANAGEMENT_REQUEST.md`, guide `docs/INVENTORY_MANAGEMENT_INTEGRATION_GUIDE.md`, `tests/test_inventory.py`, Postman `inventory`). Before deploy: `setup-db` (creates `StockMovements`); copy `API_CONTRACT.md` 7.31–7.39 to the consumer repos.

**Update (2026-12-16):** customization group library phase 1 built (unpushed local commit): own table `CustomizationGroups`, links on items and options, `Item.customization_groups` no longer stored (inline payload converted to library groups; migration script removed), contract 7.32 and 7.33. Four new Postman collections (customization-groups, users, audit, tenants; `python3 scripts/build_postman.py`, offline check `tests/test_postman_collections.py`). Before deploy: `setup-db` on test then prod (creates `CustomizationGroups`); `scripts/add_gsi.py` for `DeliveryDateIndex` on prod `Orders`; copy `API_CONTRACT.md` 7.31–7.33 to the consumer repos. Then built (unpushed until committed): item in several categories (`Item.extra_categories`, `category_ids`, contract 7.34) and library phase 2 (`Category.customization_group_ids`, item exclusions); tests `tests/test_item_multi_category.py`. Then the partial-payment schedule (`payment_schedule`, prep gate, min order value; contract 7.36; `tests/test_payment_schedule.py`). Due dates and overdue on the schedule (flag `payment_due_dates`, contract 7.37); reminder cron job in `docs/FUTURE_RELEASES.md`; payment intent built (contract 7.38; `POST /api/pay-link/<id>/intent`, flagged-for-review payments, `partial_payment.intent_rule`; `tests/test_payment_intent.py`), shop front still has to adopt it. Next design: inventory (`docs/FUTURE_RELEASES.md`).

**Update (2026-12-13):** tenant provisioning is one command: `scripts/provision_all.py` (tenant + keys + users from
`deploy/tenants/*.json`; missing keys generated with hex-128 strength and recorded in `tenants.keys.json`; a tenant with no
users gets the default master user `yha`, SUPER_ADMIN, mfa email). Guide with every field: `docs/HOWTO/HOWTO_CREATE_TENANT.md`.
Category API verified live on the test function (alpha/beta). Still open: live check scripts read `.tenant-keys/` not the keys JSON;
API_CONTRACT.md copy to the consumer repos; nothing committed.

**Owner rule (2026-12-09):** no customer yet, so handlers may be left broken. Each phase flags the handlers it leaves un-updated in `docs/HANDLER_UPDATE_BACKLOG.md`; all are updated together after the last phase (proposed: before Phase 9) to one new API schema and handler template, drafted in `docs/new/API_HANDLER_STANDARD.md` (owner decisions S1-S6 pending), with the `BaseHandler` class specified in `docs/new/BASE_HANDLER_SPEC.md` (S7, implemented in that pass).

**Update (2026-12-09):** Phase 4 steps 4.1–4.7 are built and tested offline
(12 suites pass on moto); step 4.1 is committed (`3ccb240`), the rest is
uncommitted. Nothing deployed. Resume at `docs/multi-tenancy/PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md`
(decisions 4.D5–4.D12, open questions 4.Q6 and 4.Q10–4.Q12) and the Phase 4
follow-up line in `TODO.md` (deploy checklist: setup-db, backfill, slugs, IAM,
`X_API_KEY_CONSOLE`). Next: commit when the owner asks; send
`nahoana-tenant-admin/docs/NAHOANA_TENANT_DB_REQUIREMENTS_FOR_ADMIN.md` (updated)
for the confirmations; live checks on the test function; then Phase 4B (audit
log) or 5.

**Project state (2026-12-07):** Phases 0 (seed), 1 (tenant foundation) and
**2 (tenant settings and branding)** are done and pushed to `main`
(Phases 0–1: `9f6ecf7`, `f5e2e1b`; Phase 2: `181f98e`).
Phase 1: API key → tenant, `tenant_id` stamped and checked on every
record (and visible on the models). **Phase 3 preliminary change built
(uncommitted):** all tenants share each table, `tenant_id` is in every
key, 12-character IDs, per-tenant cache dictionaries (Phase 3 record 3.D5). Phase 2: business
values are per-tenant settings, per-tenant email sender and branding,
per-tenant token keys, per-tenant storefront routes and cache TTL, typed
models, DAO tenant guard, escaped email HTML. All six suites pass offline
(moto). Nothing deployed.

**What this repo is:** the multi-tenant backend for Nahoana customers, forked
from Sweet Vanilla's `sw-db-lambda` @ `e180593`. Design:
`docs/MULTI_TENANCY_REQUEST.md`.

**Decisions (owner, 2026-12-07):**
1. Multi-tenancy model: **one shared Lambda, shared tables.** The API key
   identifies the tenant; every record carries `tenant_id`, which becomes
   part of each model's primary key. (Clarified 2026-12-07, Phase 3 record
   3.8: tables per tenant was never the intent. Built in 3.D5.)
2. Scale: 2–10 tenants in 12 months, onboarded by us (provisioning by script,
   no self-serve).
3. **Do not change `sw-db-lambda`.** Build multi-tenancy in this new repo,
   forked from it, rather than from scratch.
4. Sweet Vanilla migrates onto this backend **later, once proven**. Keep
   payloads, token formats, platform env var names and base table names
   compatible (business env vars became tenant settings in Phase 2).
5. Repo: `nahoana-tenant-db`, local path `nahoana-tenants/nahoana-tenant-db`,
   next to `nahoana-core-front`.
6. **Records carry `tenant_id`**, stamped on write and checked on every read,
   in addition to `tenant_id` being part of every key (two independent
   barriers).
7. **One shared admin console** for all tenants. Staff log in to a tenant
   and get a tenant-scoped staff session; roles are enforced by the backend.
8. The roadmap covers tenant lifecycle, usage metering, observability and
   noisy-neighbour limits, and localization. Phases 0–10 are in
   `docs/MULTI_TENANCY_ROADMAP.md`.

**Standing rules:** see the "This repository" section of `CLAUDE.md`. In
short:
- never touch Sweet Vanilla resources
- don't edit `sw-db-lambda`; log upstream fixes in `PORTING.md`
- record decisions here and in `TODO.md` as they happen
- never commit AWS identifiers or secrets

**AWS (2026-12-07):** the owner created the prod Lambda for this repo in the
**same AWS account and region as Sweet Vanilla's `sw-db-lambda`**. This
settles the AWS-account open decision. The identifiers are only in the
git-ignored `.deploy.env`.

Its state when checked (console defaults, nothing deployed):
- the handler is the console default, not `quart_app.handler`
- 128 MB memory and a 3 s timeout
- a different Python runtime from `sw-db-lambda`
- no env vars
- the role has CloudWatch Logs only, with no DynamoDB or SES access
- public Function URL (the app's API-key check is the gate)
- **test function** created by the owner the same day: 512 MB, 900 s
  timeout, reserved concurrency 2. Like prod, it still has the console's
  default handler and Python runtime, no env vars, and a Logs-only role.

**Table naming (owner rule, 2026-12-07):** every table of the prod Lambda
starts with `nh_`, every table of the test Lambda with `nh_test_`
(`TABLE_PREFIX`). In production the app refuses to start otherwise, so
Sweet Vanilla's unprefixed tables in the shared account are unreachable.
IAM should grant `nh_*` (prod, with a deny on `nh_test_*`) and `nh_test_*`
(test) only (3.Q2).

**Open questions:** numbered per phase in `docs/multi-tenancy/` (index:
`docs/multi-tenancy/README.md`). The next phase's questions (Phase 3: 3.Q2–Q5) need
answers before that work.

**Next action:**
0. Phase 2 follow-ups, when the owner picks them up: the admin console
   request items (feature flags, `TenantSlugs`, `config_version`,
   `GET /api/tenants/current`).
1. **Phase 3 done (2026-12-08).** The test function runs this code with
   tenants `alpha` / `beta`; live isolation (4/4) and the exit check (30/30)
   pass against it. Before the first prod deploy: the prod role policy and
   prod env vars (TODO.md). Next phase per the roadmap: Phase 4 (staff auth
   for the shared console) or Phase 6 (observability and limits); owner to
   choose.
2. Only after setup: copy `API_CONTRACT.md` to `nahoana-core-front`. This is
   deferred by the owner (Phase 1 record, 1.4).

## Session log

### 2026-12-09: Phase 4 steps 4.2–4.7
- New: `src/business_logic/auth_logic.py` (slug resolution, login, OTP challenge, tokens, refresh, lockout, limits, reset), `user_logic.py` (claims, rank guards, last admin, session ending), `src/config/route_roles.py`, `src/handlers/tenant_management.py`, `src/utils/features.py`, `password_rules.py`, `src/services/staff_email.py`; models `TenantSlug`, `StaffSession`, `AuthAttempt`, `UserClaim` (+ DAOs); `dynamodb_service.update_item`, `transact_write`, `enable_ttl`; scripts `tenant_users.py`, `backfill_user_claims.py`; `provision_tenant.py --slug`.
- Changed: `check_api_key()` (console branch, token validation, role table), `user_management.py` (rewritten again), `Tenant` (`slug`, `config_version`), `User` (login-tracking fields), VIEWER guards in `order_management.py` / `analytics.py`, IAM policies, `API_CONTRACT.md` v7.8, `CLAUDE.md`.
- Decision worth knowing: staff calls use `g.api_scope = "admin"` (4.D5).
- Tests: new `test_staff_auth`, `test_route_roles`, `test_user_scripts`; `test_user_routes` and `test_provision_tenant` extended. All 12 pass.

### 2026-12-07: Phase 0, seed
- Cloned the empty remote. Extracted `git archive e180593` from
  `sw-db-lambda` (tracked files only: no `.env`, build output, local DB data
  or untracked docs).
- `build_lambda.sh`:
  - no default function name; `--func_name` is required to deploy or sync env
  - refuses `sw-db-lambda` and `test-sw-db-lambda`
- `src/config/config.py`: Sweet Vanilla defaults removed (store address,
  phone, emails, `SES_SOURCE_EMAIL`, `STORE_NAME`). The order-number prefix
  defaults to `NH`.
- `src/business_logic/payment_logic.py`:
  - the internal payment notification goes to `STORE_EMAIL` (skipped with a
    warning when unset) instead of a hard-coded Sweet Vanilla address
  - email subjects use `STORE_NAME`
- `scripts/seed_from_csv.py`: usage examples renamed away from
  `test-sw-db-lambda`.
- Docs:
  - `CLAUDE.md`: "This repository" header, defaults corrected, API contract
    sync retargeted to `nahoana-core-front`
  - `docs/MULTI_TENANCY_REQUEST.md`: moved from `sw-db-lambda` and rewritten
    for this repo
  - `PORTING.md`, this file, `TODO.md` section
- `sw-db-lambda`: the uncommitted design doc and `CLAUDE.md` section I had
  added there were removed. It's back to its prior state.
- Verified:
  - `tests/test_payment_integrity.py` and
    `tests/test_preorder_client_identity.py` pass (throwaway venv with
    `requirements.txt` + boto3)
  - `GET /api/health` returns 200; an unauthenticated list call returns 401
  - `build_lambda.sh` guards checked with `--build false`

### 2026-12-07: CLAUDE.md and TODO.md cleanup
- `TODO.md` (692 → 450 lines):
  - removed inherited `__FIXED__` and `__SUPERSEDED__` history, and the Sweet
    Vanilla-only deploy-coordination item
  - kept the multi-tenancy section, the two open items
    (`client_id` check on `/orders/create`, the `DYNAMODB_HOST` mismatch) and
    the ideas roadmap
  - new rule: resolved items are deleted, not marked fixed
- `CLAUDE.md`:
  - Sweet Vanilla consumer names (`sw-admin-console`, `sw-shop-front-lambda`,
    `sw-ecom-lambda`) replaced with "the admin console" and "the storefront"
  - `test-sw-db-lambda` references made generic
  - PR references removed; the wrong "(dev default)" note on the API keys
    fixed
  - deploy section no longer names Sweet Vanilla's functions
  - the "This repository" rules and the API contract rule still name Sweet
    Vanilla on purpose

### 2026-12-07: multi-tenancy roadmap
- Owner decisions 6–8 above (record `tenant_id`, shared admin console,
  roadmap scope).
- New `docs/MULTI_TENANCY_ROADMAP.md`: principles, Phases 0–10 with goal,
  scope, key files and exit criteria, the go-live gate, a leftover-to-phase
  table and open decisions.
- `docs/MULTI_TENANCY_REQUEST.md`: record `tenant_id` barrier and shared
  console added; rollout now points to the roadmap; acceptance criterion 10
  added.
- `CLAUDE.md` links the roadmap. `TODO.md` tracks one status line per phase.

### 2026-12-07: prod Lambda created by the owner
- The function exists in the same account and region as `sw-db-lambda`.
  Identifiers are in the git-ignored `.deploy.env` (added to `.gitignore`).
- Read-only checks only; no AWS changes made. Gaps before a first deploy are
  listed in "Resume here".
- Test function created by the owner (identifiers in `.deploy.env`):
  reserved concurrency 2, 512 MB / 900 s. Handler, runtime, env vars and
  IAM still need setting, the same as prod.

### 2026-12-07: Phase 1, tenant foundation
- New:
  - `src/utils/tenant_context.py` (ContextVar, fail-closed, `tenant_scope()`)
  - `src/utils/tenant_cli.py` (`--tenant` for scripts)
  - `src/models/tenant.py`, `src/models/tenant_api_key.py`
  - `src/dao/tenant_dao.py` (`TenantDAO`, `TenantApiKeyDAO.issue()` / `find_active()`)
  - `tests/test_tenant_isolation.py`, `requirements-dev.txt` (moto)
- Changed:
  - `quart_app.py`: `check_api_key()` resolves key → tenant; platform key
    for `/api/platform/*`; context cleared per request; new
    `POST /api/platform/setup-db`; `POST /api/setup-db` is tenant-admin only
  - `BaseModel`: `table_name` → `base_table_name` plus `get_table_name()`
    per request; IDs no longer carry prefixes
  - `dynamodb_service.py`: `tenant_id` stamped on every write and checked
    on every read (`check_tenant_items()`); originally stripped on read,
    now kept and visible on the models (see the 2026-12-07 entry below)
  - `BaseDAO`: per-tenant cache namespace; `batch_get` checked; tenant errors
    re-raised unwrapped
  - `PaymentClaimDAO`: raw read checked
  - `db_setup.py`: `setup_platform_tables()`
  - `config.py`: `X_API_KEY_ADMIN` / `X_API_KEY_ECOM` replaced by
    `X_API_KEY_PLATFORM`
  - scripts: `--tenant`; `seed_from_csv.py` reads `TENANT_ADMIN_API_KEY`
- Design adjustment: untagged records are governed by a new
  `allow_untagged_records` tenant flag, separate from `legacy_token_secret`.
- Docs: `CLAUDE.md` ("Multi-tenancy" section, auth, config, DB setup,
  removed code), `API_CONTRACT.md` v7.0, roadmap Phase 1 marked done with
  "as built" notes, design doc, `TODO.md`.
- Verified: `test_tenant_isolation.py` (6 checks), `test_payment_integrity.py`
  (7, now inside a test tenant, plus an assertion that transactional writes
  are stamped), `test_preorder_client_identity.py` (4). All pass.

### 2026-12-07: per-phase records
- New `docs/multi-tenancy/`: `README.md` (index and upkeep rules) plus one
  record per phase (`PHASE_00` … `PHASE_10`).
- Phases 0 and 1: every question with the owner's dated answer, the
  decisions made while building (1.D1–D11), resolution and verification.
- Phases 2–10: answers already given (e.g. same AWS account, shared admin
  console, Sweet Vanilla migrates later), prerequisites and numbered open
  questions.
- The roadmap links each phase to its record. Phase 1's "as built" notes
  moved to its record. `CLAUDE.md` now requires recording answers and
  decisions there in the same turn.

### 2026-12-07: first commit
- `9f6ecf7` "Seed from sw-db-lambda @ e180593 + multi-tenancy Phase 1
  (tenant foundation)", pushed to `origin/main` (the first commit on the
  repo). Secret scan before committing: no AWS identifiers or keys;
  `.deploy.env` stays ignored.

### 2026-12-07: API contract copy deferred
- The owner decided not to copy `API_CONTRACT.md` to `nahoana-core-front`
  until setup is complete. Recorded as 1.4 in the Phase 1 record, and in
  `TODO.md` (backlog).

### 2026-12-07: table naming rule
- Owner rule: tables start with `nh_` (prod) and `nh_test_` (test). Recorded
  as 3.3 in the Phase 3 record.
- Enforced in code:
  - `_check_table_prefix()` in `config.py` refuses any other `TABLE_PREFIX`
    in production
  - `validate_table_prefix()` on tenants (non-empty, `_`-terminated, `test_`
    reserved)
  - `get_table_name()` refuses an empty tenant prefix
- Tests now use `nh_test_` and add `check_prefix_rules`; all 18 checks pass.
- Consequence: Sweet Vanilla's migration (Phase 10) becomes a data copy into
  `nh_` tables instead of reusing its tables (10.3). Confirmed by the
  owner the same day (10.4).

### 2026-12-07: `tenant_id` visible on the models
- Owner asked for `tenant_id` to be explicit on the models rather than
  implicit in the storage layer (Phase 1 record, 1.6 / 1.D12, superseding
  1.D2).
- The 13 tenant table models set `self.tenant_id = self.current_tenant_id()`
  in `__init__` and return it from `to_dict()`, so it's in API responses
  (`API_CONTRACT.md` v7.1). `from_dict()` never reads it; it's set-once
  (`BaseModel.__setattr__`).
- Storage layer: no longer strips `tenant_id` on read; a write whose item
  names another tenant now raises `TenantMismatchError`.
- Tests: isolation suite asserts `tenant_id` in responses, an update body
  can't change it, and a model built for A can't be saved under B. The
  payment race test now runs its threads in a copy of the tenant context.
  All three suites pass.

### 2026-12-07: Phase 2 (tenant settings and branding) done
- Owner answers 2.1–2.5: core required settings; shared sender plus own
  verified domain; branding dict on shared templates; settings edited with a
  script. 2.4 (one platform geocoding User-Agent) taken as the default.
- Built: typed settings model `src/models/tenant_settings.py`
  (`TenantSettings` + section classes, after owner feedback 2.6: no opaque
  dicts) read via `current_settings()` in `src/config/tenant_settings.py`, `src/utils/token_keys.py` (per-tenant token keys),
  `scripts/tenant_settings.py`, per-tenant sender in `EmailService`, all 10
  templates branded per tenant, business env vars removed from `config.py`
  (`SES_SHARED_SENDER`, `GEOCODING_USER_AGENT` added).
- `tests/test_tenant_settings.py` (9 checks) passes, covering all four exit
  criteria; the other three suites still pass.
- Decisions 2.D1–2.D10 in the Phase 2 record (2.D10: typed classes, superseding 2.D1). `API_CONTRACT.md` v7.2.
- Not committed. Next: Phase 3 (AWS setup), blocked on 3.Q2–Q5.

### 2026-12-07: admin console settings request
- Reviewed `docs/ADMIN_CONSOLE_TENANT_SETTINGS_REQUEST.md` (from
  `nahoana-tenant-admin`). Owner answers 2.7–2.11: separate `slug` default
  `tenant_id`, stored in a `TenantSlugs` table (several storefront slugs
  later); defaults timezone `UTC`, currency `CAD`, Sweet Vanilla colours;
  feature flags enforced by the backend.
- Added every requested setting as typed sections (2.D11–2.D13);
  `orders_group` and `links.order_view_expiry_seconds` now used by the
  backend (`ORDER_UPDATE_LINK_TTL_SECONDS` removed). All suites pass.
- Still to build: flag enforcement, `TenantSlugs` + slug lookup,
  `config_version`, `GET /api/tenants/current`. Open: 2.Q7 (gateway
  secrets: Parameter Store vs Secrets Manager), 2.Q8 (Phase 4 answers).

### 2026-12-07: Phase 2 hardening and follow-ups (owner requests)
- Helpers moved out of models into `src/utils/`, exceptions into
  `src/exceptions/` (2.D14, 2.D15).
- Every model typed (2.D16); `TenantDAO` / `TenantApiKeyDAO` split; every
  DAO method checks the tenant explicitly (1.D13); tenant-conditional
  deletes; cache bounded per tenant with owner checks and copies (1.D14).
- Per-tenant storefront routes (2.D17) and cache TTL (2.D18), 60 s default
  with recorded acceptance for longer (2.D19, Phase 3 onboarding checklist).
- 2.Q7 answered (2.15): gateway credentials in SSM Parameter Store.
- Email HTML escaping in all templates; OTP and password-reset emails get
  HTML bodies; OTP from `secrets`; no secrets in logs; reset links
  URL-encoded (2.D20). Offered back to `sw-db-lambda` via `PORTING.md`.
- Tests: `test_typed_models_and_dao.py`, `test_email_escaping.py` (new);
  all six suites pass.
- Committed and pushed to `main`.

### 2026-12-07: 2.Q8 answered
- Slug in the console route (`/t/<slug>/…`) on one given domain or
  sub-domain (Phase 4 record 4.2, Phase 2 record 2.16).
- Shared console built in `nahoana-tenant-admin` once all backend work is
  finalized, not now (4.3). Supersedes the console request's "now".

### 2026-12-07: Phase 3 questions answered
- 3.4 IAM: one pattern per Lambda (`nh_*` + deny `nh_test_*` / `nh_test_*`).
- 3.5 Both functions: Python 3.15, 900 s, 512 MB memory, 512 MB ephemeral,
  reserved concurrency 2. Build must target Lambda's Python/OS (3.D3).
- 3.6 Test tenants `alpha` / `beta`.
- 3.7 Issued keys go to a git-ignored text file (`.tenant-keys/`); the owner
  configures each consumer with its keys.

### 2026-12-07: shared tables clarification (Phase 3 preliminary change)
- Owner: all tenants share one set of tables; records owned via `tenant_id`;
  IDs stay plain (3.8). Supersedes the tenant-prefix half of 3.3.
- Proposed design P1–P5 in the Phase 3 record: 12-character IDs,
  `tenant_id` as partition key on every tenant model (business-value indexes
  keyed by tenant), lists as queries on the tenant's partition,
  `PaymentClaims` keyed by tenant, cache as one dictionary per tenant.
  To build before provisioning and deploy.

### 2026-12-07: shared tables built (Phase 3 record 3.D4, 3.D5)
- 3.D4 (committed `fcef28b`): `BaseDAO.get(key, consistent=False)`;
  `PaymentClaimDAO` and `PayLinkConsumptionDAO` go through `BaseDAO`.
- 3.D5 (uncommitted): physical schema derived in `BaseModel` (`tenant_id`
  HASH + declared ID RANGE; indexes `tenant_id` + declared attribute);
  `table_key()` adds the tenant to every key; scans become partition
  queries; 12-character IDs; per-owner cache dictionaries;
  `PayLinkConsumption.consumption_key`; `validate_tenant_id()` replaces
  `validate_table_prefix()`; `Tenant.table_prefix` /
  `allow_untagged_records`, `POST /api/setup-db` and `SETUP_COMPLETED`
  removed; one `POST /api/platform/setup-db` creates every table.
- Docs: `CLAUDE.md`, `API_CONTRACT.md` 7.5, roadmap, design-doc banner,
  Phase 1/3/7/10 records, `TODO.md`.
- All six suites pass offline (moto).

### 2026-12-07: function architecture read (Phase 3 record 3.D3)
- One read-only `aws lambda get-function-configuration` per function: both
  `x86_64`, `python3.15`, 512 MB / 900 s / 512 MB ephemeral (as in 3.5).
- Build fix design recorded in 3.D3.

### 2026-12-07: build fix done (Phase 3 record 3.D3)
- `build_lambda.sh`: Linux wheels for Python 3.15 (`--python-version 3.15
  --implementation cp --abi cp315 --platform manylinux2014_<arch>
  --platform manylinux_2_28_<arch> --only-binary=:all:`); `--arch` flag, else
  read from the deploy targets (must all match and run `python3.15`), else
  `x86_64`; compiled-file check before zipping.
- `requirements-prod.txt` pinned: quart 0.23.1, aiohttp 3.14.5, mangum 0.22.0.
- Verified: build-only run passes (all `cpython-315-x86_64-linux-gnu`, 3.8 MB
  zip); the old host-wheel build is rejected (darwin `.so` listed, no zip).

### 2026-12-07: provisioning script (Phase 3 record 3.D6)
- `scripts/provision_tenant.py`: new tenant = row + admin and ecom keys;
  existing tenant = `--issue-keys` only. Checks the tables exist (creates
  none), validates the tenant ID and settings, asks for the tenant ID to be
  typed (`--yes` to skip). Keys appended to
  `.tenant-keys/<prod|test|local>/<tenant_id>.txt` (0600) before their
  hashes are stored; never printed.
- `TenantApiKeyDAO.new_key()`, `TenantDAO.create_if_absent()`;
  `scripts/tenant_settings.py --env-file`.
- `tests/test_provision_tenant.py` (6 checks) passes; all seven suites pass.

### 2026-12-07: key rotation script (Phase 3 record 3.D7)
- `scripts/tenant_keys.py list|issue|revoke` (owner request). Rotation:
  issue new, switch the consumer, revoke old by `key_id` (first 12 hex of
  the hash). Revoke refuses the last active key of a scope unless
  `--allow-last`, and marks the keys-file line `# REVOKED <date>`.
- `TenantApiKey.key_id` / `revoked_at`; `TenantApiKeyDAO.list_for_tenant()` /
  `revoke()`; keys-file helpers moved to `src/utils/tenant_key_file.py`
  (new `key_id` column).
- `check_rotation` passes (revoked key → 401 through the app); all seven
  suites pass.

### 2026-12-08: first deploy to the test function; IAM blocked (Phase 3 record 3.D8)
- Owner set the test function's handler and env vars directly; SES sender
  `SES_SHARED_SENDER` verified (production access).
- Deployed to the test function only: health 200, no key 401, unknown key
  500 (no DynamoDB access yet). Prod untouched.
- IAM templates in `deploy/iam/` (test role, prod role, operator user).
  `put-role-policy` refused for the local user: nothing changed.
- Found: the test function lacks `ORDER_LINK_TOKEN_SECRET` /
  `PAY_LINK_TOKEN_SECRET`.
- Later the same day: owner applied the test role policy (verified) and
  added both token secrets. Unknown key now 401. `POST
  /api/platform/setup-db`: all 15 `nh_test_*` tables exist (first call
  outlived curl's 120 s; ~80 s to create them). Local `.env.test` created
  for scripts (git-ignored, no secrets).

### 2026-12-08: Phase 3 done (record 3.D9)
- Operator policy applied by the owner (scope checked: Sweet Vanilla's
  tables `AccessDenied`). Provisioned `alpha` and `beta` with settings.
- New live checks: `tests/live_isolation_check.py` (4/4) and
  `tests/live_exit_check.py` (30/30) against the deployed test function.
- Three inherited bugs found by them and fixed (offline regression tests;
  PORTING.md): client lookup by email/phone 500; item without SKU unsavable;
  invoice numbers `INV-<seconds>` instead of the tenant format.
- API_CONTRACT v7.6. Noted: `POST /api/items/create` answers under `result`.
- Owner request: one response structure for every endpoint, added to
  TODO.md (absorbs the `items/create` `result` item; survey of today's
  shapes and three missing `await`s in `discount_management.py`).
- Prod function set up by the owner (handler, env secrets distinct from
  test's, role policy matching the template), verified read-only. Missing:
  `ENVIRONMENT=production` and reserved concurrency 2 (TODO.md).- Owner decision 2026-12-08: no prod deploy until Phase 9. The prod function
  stays on the placeholder code; ENVIRONMENT=production and reserved
  concurrency 2 are on the TODO.md prod checklist for then.
- 2026-12-09: admin console answered the Phase 4 questions
  (`nahoana-tenant-admin/docs/STAFF_AUTH_MULTI_TENANT_REQUEST.md`). Owner
  decisions recorded as 4.5-4.13: stored bearer token revalidated per call
  (session/user reads uncached), `X-Client-IP` trusted, unified error shape,
  audit log split into Phase 4B (same transaction, separate table), operator
  script for first users, console defines the route -> role table. Open:
  4.Q6 (record-level permissions, draft later), 4.Q7-4.Q9. Nothing built yet.
- 2026-12-09: **Phase 4 step 4.1 done** (user-route fixes + one response
  structure; record 4.D2-4.D3, API_CONTRACT v7.7, nine suites pass offline).
  Decisions 4.14-4.20 recorded (owner agreed hashing codes, shipping the
  fixes first, repo names everywhere). Not committed. Next: 4.2 (tenant slug,
  slug table, `GET /api/tenants/public/<slug>`, `GET /api/tenants/current`,
  `config_version`), then 4.3 sessions/login/OTP/refresh/logout +
  `check_api_key()` + claim rows, 4.4 lockout and IP limits, 4.5 route table
  and guards, 4.6 first-user script, 4.7 tests and contract. Open: 4.Q6
  (record-level permissions, draft later), 4.Q10 (password rules, for
  `nahoana-tenant-admin`). Test venv: the scratchpad `venv` (moto, quart).
- 2026-12-09: decision 4.21 (uniqueness = within a tenant, enforced by claim
  rows; case rules proposed, to confirm) and 4.22 (requirements note written
  to `nahoana-tenant-admin/docs/NAHOANA_TENANT_DB_REQUIREMENTS_FOR_ADMIN.md`;
  update it at each Phase 4 step). Claim rows move from step 4.3 to the
  start of 4.3's user work (needs the user model change first).
- 2026-12-09: `nahoana-tenant-admin` answered the Phase 4 open questions; owner approved
  password reset keyed by workspace + username. Built as step 4.8 (decision 4.D13): forgot/reset by
  username (limit per workspace + username, hashed key, 30-min code, 5 wrong codes kill it, 1 s
  floor), set-password link `/t/<slug>/auth/reset-password?username=&reset_code=`,
  `GET /users/password-rules`, same-as-current refusal, username rule 3-64 `[A-Za-z0-9._-]`,
  `override-items`/`override-address` ADMIN. Contract v7.9; replies to C1-C12 are in
  `docs/multi-tenancy/STAFF_AUTH_OPEN_QUESTIONS_FOR_ADMIN.md`. Next: deploy the test function
  and create `alpha` / `beta` (each AWS step needs the owner's go-ahead).
- 2026-12-09: sort_order gate (4.D14) and Phase 4B audit log built, offline-tested, not deployed:
  `AuditEvents` / `PlatformAuditEvents`, `src/utils/audit.py`, `BaseDAO.save_with`, `GET /api/audit/events`
  (+ export, platform read), events for auth, passwords, users, payments, audit access. Orders, refunds,
  credit, invoices, tenant changes wait for the handler pass (backlog). Contract v7.10. Next: owner review,
  then the AWS steps (test deploy, `alpha` / `beta`) when approved.
