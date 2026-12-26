# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## This repository

`nahoana-tenant-db` is the **multi-tenant backend** for all Nahoana customers. It was seeded from Sweet Vanilla's `sw-db-lambda` at commit `e180593` (fresh git history), the same way `nahoana-core-front` was seeded from `sw-shop-front-lambda`. **Multi-tenancy Phase 1 (tenant foundation) is implemented** — see "Multi-tenancy" under Key Patterns. Sections not yet touched by the later phases still describe the seeded app's behaviour (e.g. business settings from env until Phase 2). Design: [docs/MULTI_TENANCY_REQUEST.md](docs/MULTI_TENANCY_REQUEST.md). All phases (0–10), exit criteria and the go-live gate: [docs/MULTI_TENANCY_ROADMAP.md](docs/MULTI_TENANCY_ROADMAP.md). **Each phase has its own record in [docs/multi-tenancy/](docs/multi-tenancy/README.md)**: every question asked and the owner's answer (dated), decisions made while building, the resolution and its verification, and the questions still open. Record an answer or decision in the phase's file in the same turn it happens (rules in that folder's README). Current state and next step: the "Resume here" block in [WORK_STATE.md](WORK_STATE.md).

- **Never deploy to, write to, or reuse credentials of any Sweet Vanilla resource**: the `sw-db-lambda` and `test-sw-db-lambda` functions, Sweet Vanilla's DynamoDB tables, its SES identity, its API keys and its token secrets. `build_lambda.sh` has no default function name and refuses those two function names.
- **Do not edit `sw-db-lambda` from here.** Record its later fixes that need porting in [PORTING.md](PORTING.md).
- **Compatibility rule:** Sweet Vanilla moves onto this backend later, and `nahoana-core-front`'s `backend-swdb` adapter talks to it unchanged. Keep these compatible with `sw-db-lambda`: routes, request and response payloads, token formats (`X-Order-Token`, the `<exp>.<scope>.<hmac>` link token, `X-Pay-Link-Token`), platform env var names and base table names. Business settings are no longer env vars: they're per-tenant settings (Phase 2), and Sweet Vanilla's values become its tenant settings at migration.
- **Sweet Vanilla values were removed from the seed.** Business values (store, tax, delivery pricing, email sender and flags, order-number prefix, branding) are per-tenant settings since Phase 2; see "Tenant settings" below. Email templates carry no Sweet Vanilla branding.
- Everything worth remembering (decisions, answers, open questions) is written into `WORK_STATE.md` and `TODO.md` as it happens, never only in the conversation. Never record AWS identifiers or secrets in a committed file.

## Project Overview

**nahoana-tenant-db** (seeded from **sw-db-lambda**) is an async REST API backend for a retail/e-commerce platform, originally built for **Sweet Vanilla**. It handles clients, orders, items, categories, discounts, payments, invoices, analytics, and multi-location (market) management.

Built with **Quart** (async Flask-like framework), backed by **DynamoDB**, and deployed as an **AWS Lambda function** via Mangum. Local development uses a Docker-based local DynamoDB instance.

## Development Commands

```bash
# Install dependencies
pip install -r requirements.txt

# Start local DynamoDB
docker-compose up -d

# Run the app locally (http://localhost:5001)
python quart_app.py

# Initialize every table of this environment (idempotent — skips tables that already exist):
# the platform tables and the shared tenant tables. Platform key; once per environment,
# adding a tenant creates no table.
curl -X POST -H "X-API-KEY: $X_API_KEY_PLATFORM" -H "X-Platform-Operator: <your name>" http://localhost:5001/api/platform/setup-db

# Provision a tenant (Phase 3 record 3.D6): registry row + one admin and one ecom key.
# Asks you to type the tenant ID first (--yes to skip). Creates no table. Plaintext keys
# are appended to .tenant-keys/<prod|test|local>/<tenant_id>.txt (git-ignored, 0600),
# written BEFORE their hashes are stored; never printed.
python3 scripts/provision_tenant.py --env-file .env.test --tenant-id alpha --name "Alpha Test Bakery" [--settings alpha.json]
# Several tenants at once from a JSON file (validated whole before any write; existing ones skipped): deploy/tenants/tenants.json
python3 scripts/provision_tenant.py --env-file .env.test --tenants-file deploy/tenants/tenants.json deploy/tenants/tenants.keys.json   # one file or several, merged by tenant_id
# Step-by-step guide with every field explained: docs/HOWTO/HOWTO_CREATE_TENANT.md
# Everything at once (tenant + keys + users), from one file or several: missing keys are generated (hex 128, as openssl rand -hex 128) and recorded in the
# keys JSON (tenants.keys.json); a tenant with no users gets the default master user (yha, ya.nahoana+<tenant_id>@gmail.com,
# SUPER_ADMIN, mfa email); users without `mfa` get email. Re-runnable: existing tenants/users are skipped.
python3 scripts/provision_all.py --keys-only --tenants-file deploy/tenants/tenants.json --keys-file deploy/tenants/tenants.keys.json   # step 1: keys, local only
python3 scripts/provision_all.py --env-file .env.test --tenants-file deploy/tenants/tenants.json deploy/tenants/tenants.keys.json deploy/tenants/tenants.users.json
python3 scripts/tenant_users.py --env-file .env.test from-files deploy/tenants/tenants.users.json                                   # the users of the same files
# Existing tenant: name/settings change via tenant_settings.py, never provision_tenant.py
# Keys and rotation (3.D7): list (key_id = first 12 hex of the hash, never plaintext),
# issue (same as --issue-keys), revoke (marks the keys-file line "# REVOKED <date>";
# refuses the tenant's last active key of a scope unless --allow-last).
# Rotate: issue new -> switch the consumer -> revoke old. A revoked key gets 401;
# warm containers may accept it for up to 60 s (platform cache TTL).
python3 scripts/tenant_keys.py --env-file .env.test --tenant alpha list
python3 scripts/tenant_keys.py --env-file .env.test --tenant alpha issue --scopes ecom --label "rotation 2027-01"
python3 scripts/tenant_keys.py --env-file .env.test --tenant alpha revoke --key-id 3f9a1c07b2de
# Its slug (the public name in the console URL /t/<slug>; default = tenant ID): at creation with
# --slug, or later (claims the new slug, releases the old one)
python3 scripts/provision_tenant.py --env-file .env.test --tenant-id alpha --slug alpha-bakery
# Then its settings
python3 scripts/tenant_settings.py --env-file .env.test --tenant alpha set --file alpha.json
# Its first staff user (Phase 4 step 4.6): the set-password link goes to a 0600 file under
# .tenant-keys/<env>/<tenant>-set-password.txt, never printed. --role ADMIN | SUPER_ADMIN | ...
python3 scripts/tenant_users.py --env-file .env.test --tenant-id alpha create --username owner --email owner@alpha.example --role ADMIN
python3 scripts/tenant_users.py --env-file .env.test --tenant-id alpha list
# Change a user's email / set a user's password (password asked twice on the terminal, hidden; with no
# terminal it is read from NAHOANA_NEW_PASSWORD; never a command-line argument). update-password ends the
# user's sessions and clears any lockout and pending reset code.
python3 scripts/tenant_users.py --env-file .env.test --tenant-id alpha update-email --username owner --email new@alpha.example
python3 scripts/tenant_users.py --env-file .env.test --tenant-id alpha update-password --username owner
# Before deploying the uniqueness-by-claims code to an environment with existing users (dry run by default):
python3 scripts/backfill_user_claims.py --env-file .env.test [--tenant-id alpha] --apply

# Build and deploy Lambda (--func_name is required; region defaults to ca-central-1)
./build_lambda.sh

# Build only, no deploy
./build_lambda.sh false

# Build and deploy to a specific function / region
./build_lambda.sh true <function-name> <region>

# Sync .env against a deployed function's env vars without building/deploying
./build_lambda.sh --build false --env_action diff --func_name <function-name> --region <region>
```

Tests are plain scripts, run from the repo root (dev dependencies: `pip install -r requirements-dev.txt`):

```bash
python3 tests/test_tenant_isolation.py        # multi-tenancy barriers, offline via moto (no Docker/AWS)
python3 tests/test_payment_integrity.py       # atomic duplicate-transaction rejection
python3 tests/test_caller.py                # Caller: kinds, role comparison, legacy scope strings (no AWS)
python3 tests/test_audit_coverage.py        # every write leaves an audit event (generic + hand-written), masking, isolation (moto)
python3 tests/test_order_handler.py          # orders: create/update/items/tip/status/cancel, order token, link tokens (moto)
python3 tests/test_preorder_handler.py        # preorders: client identity rule, server-derived prices (moto)
python3 tests/test_items_handler.py           # items: lookups, aliases, options, customization groups (moto)
python3 tests/test_analytics_handler.py       # dashboard, revenue, order statistics (moto)
python3 tests/test_pay_link_notification_handlers.py   # pay links and inquiries (moto)
python3 tests/test_tenant_settings.py
python3 tests/test_typed_models_and_dao.py
python3 tests/test_email_escaping.py          # pure rendering, no AWS
python3 tests/test_user_routes.py             # user routes: field allowlists, claims uniqueness, hashed single-use codes, no email enumeration (moto)
python3 tests/test_staff_auth.py              # staff sessions, roles, guards, lockout, limits, OTP, feature gates (moto)
python3 tests/test_route_roles.py             # every registered route is in the route -> minimum-role table
python3 tests/test_user_scripts.py            # tenant_users.py and backfill_user_claims.py (moto)
python3 tests/test_response_shape.py          # one response structure: source scan + runtime (moto)
python3 tests/test_provision_tenant.py        # provision_tenant.py + tenant_keys.py (rotation, revoked -> 401), moto; keys to a temp dir
python3 tests/test_provision_all.py           # provision_all.py: generated keys recorded in the keys JSON (also --keys-only), default master user, moto
python3 tests/test_ops_features.py             # bulk order status, prep queue, market hours, waitlist: feature flags, roles, storefront key, isolation, feature gates (moto)
python3 tests/test_postman_collections.py     # runs every generated Postman collection against the app (offline): examples work, expected statuses match
python3 tests/test_delivery_tracking.py        # delivery estimate and order tracking: pricing, validation, order token, timelines, isolation (moto)
python3 tests/test_market_handler.py            # market_management on BaseHandler: CRUD, nested validation, geocoding (faked), active/available-dates, roles, isolation (moto)
python3 tests/test_discount_handler.py          # discount_management on BaseHandler: CRUD, validation, aliases, lookup, bulk, roles, isolation (moto)
python3 tests/test_client_handler.py            # client_management on BaseHandler: CRUD, duplicate hint, merge (rollback), notes, store credit, roles, isolation (moto)
python3 tests/test_invoice_handler.py           # invoices_management: create (order token), list filters, narrow update, status, resync, reconcile, soft delete / purge, roles (moto)
python3 tests/test_payment_handler.py           # payment_management: create cascade, derived token, duplicate transaction, refunds, cancel/failed, store credit, roles, isolation (moto)
python3 tests/test_e2e_scenarios.py              # the end-to-end scenarios (scripts/e2e) for the 3 example tenants, offline on moto: every step comes back as expected
python3 tests/test_api_contract_v2.py           # API_CONTRACT_V2.md is up to date with the code (offline)
python3 tests/test_api_contract_routes.py       # API_CONTRACT.md (frozen V1) lists every method and alias of every mounted resource (offline)
```

Live checks against the **deployed test function and real DynamoDB** (Phase 3 record 3.D9). They need
`.deploy.env`, `.env.test`, the test tenants' keys in `.tenant-keys/test/` and the operator IAM policy
(`deploy/iam/`), and refuse to run unless `TABLE_PREFIX` is `nh_test_`:

```bash
python3 tests/live_isolation_check.py --env-file .env.test   # alpha vs beta over HTTP; hard-deletes what it creates
python3 tests/live_exit_check.py --env-file .env.test --customer-email <inbox>   # alpha end to end: catalogue, order,
#   invoice, payment, pay-link, order link, SES emails; keeps its records (tagged "phase3-exit <run>")
```

## Architecture

### Layer Stack
```
Handlers (Blueprints) → Business Logic → DAO → DynamoDB Service → DynamoDB
```

- **`src/handlers/`** — one blueprint per URL prefix, grouped by kind (`RouteRegistry.discover()` walks the subfolders and mounts each blueprint from `src/config/route_manifest.json`): `crud/` is every `BaseHandler` resource (category, client, customization group, discount, inventory, stock count, invoice, item, market, notification, order, payment), `flow/` is the `NhBlueprint` service routes with no CRUD to declare (analytics, delivery, order tracking, pay link, preorders), `tenant/` is everything about a tenant's own staff and workspace (`user_management` = the staff-user `BaseHandler` plus the sign-in routes in `user_auth.py`, `tenant_management`, `audit_management`), `platform/` is the Nahoana-operator routes (`platform_tenants`, `platform_audit`). No handler is a plain Quart `Blueprint`: a new one is a `BaseHandler` if it is the CRUD of a record, else an `NhBlueprint`, placed in the folder of its kind.
- **`src/business_logic/`** — Complex multi-step operations, grouped like the models: `catalog/` (items, customization library, markets and their hours), `customer/` (clients, notifications, waitlist, tracking), `sales/` (orders, invoices, payments, pay-link, delivery, tax regions, payment schedule and intent, prep queue), `inventory/`, `tenant/` (auth, users, features, tenant lifecycle, platform access, audit view, `db_setup`), `reporting/` (analytics). **Every module is a class on `BaseLogic` (`src/core/base_logic.py`)**: classmethods only, no instances, no loose module-level functions; `BaseLogic` carries the shared pieces (`dao`, `label`, `settings()`, `feature_enabled()`, `ensure_feature()`, `find()`, `load()`), a new logic module extends it. `OrderLogic` handles pricing, tax and delivery cost, `InvoiceLogic` invoice generation, `PaymentLogic` payment creation (validation, status cascade, notification emails), shared by `POST /api/payments/create` and the pay-link payments endpoint — see "Payment Flow" and "Pay-Link Payment Flow". **Constants and regexes are not defined next to the rules:** values, status sets, field lists and error text live in `src/business_logic/constants.py` (one section per source module) and compiled patterns in `src/business_logic/patterns.py`; `constants.py` must stay a leaf (import only `src.models.constants`, `src.services.audit` and the standard library), because importing schemas, models or logic classes into it makes circular imports. A value built from those classes (`ItemLogic.COMPONENTS`, `OrderService.SENTINELS`) stays in its own module. A name used by two modules must mean one thing: give a different set a different name. In a classmethod never rebind `cls` (`cls, key, _ = ...` broke `ItemLogic`); name the local `model`.
- **`src/dao/`** — Repository pattern, in the same five groups as the models below (`catalog/`, `customer/`, `sales/`, `inventory/`, `tenant/`); the base class is `src/core/base_dao.py`. `base_dao.py` provides generic CRUD (get, create, update, save, delete, soft_delete, batch_get; `get(key, consistent=True)` is a strongly consistent read that skips the cache, and a dict with every key attribute, e.g. `{"invoice_id", "exp"}`, is a direct key read — no DAO calls DynamoDB directly) **plus paginated variants** (`list_page`, `list_page_by_gsi`). Specialized DAOs extend it for GSI queries and domain-specific operations.
- **`src/services/dynamodb_service.py`** — Low-level DynamoDB wrapper (put_item, get_item, query_by_gsi, batch_get, scan, delete_item, **scan_table_paginated**, **query_by_gsi_paginated**). Lazy singleton via `get_dynamodb()`; `quart_app.py` calls it once at Lambda init (when `AWS_LAMBDA_FUNCTION_NAME` is set) so the ~150 ms to build the resource is not on the first request.
- **Start-up cost** (`docs/SRC_REGROUP_AND_STARTUP_REQUEST.md`): `import quart_app` is ~1.0 s locally and 1.0 to 1.9 s of Lambda init (905 modules, ~130 MB used); Quart/Flask/Hypercorn/Werkzeug are ~340 ms and boto3 ~180 ms of it, both needed. Do not add work at import time (no hashing, no network, no client creation outside the Lambda pre-warm): `_DUMMY_PASSWORD_HASH` in `constants.py` is a fixed hash for that reason, and it must be a hash made with werkzeug's current default parameters so a wrong-user login takes as long as a real one. `boto3` is imported inside the S3 and SES helpers. SnapStart is not an option (owner). Memory is not worth trimming (it is loaded code); the Lambda memory setting mainly buys CPU (scrypt login: 0.39 s at 512 MB, 0.22 s at 1024 MB), and login is staff-only, so choose it from storefront-route measurements.
- **`src/business_logic/tenant/db_setup.py`** — Idempotent DynamoDB table bootstrap. `setup_all_tables()` creates every missing table of the environment — the platform tables (`setup_platform_tables()`: `Tenants`, `TenantApiKeys`) and the shared tenant tables (`tenant_tables()`) — skipping tables that already exist. Called by `POST /api/platform/setup-db` in `quart_app.py`; needs no tenant context.
- **Source layout (2026-12-17).** `src/core/api/` (request/response plumbing: `nh_blueprint`, `route_registry`, `api_lifecycle`, `schema`, `request_schema`, `request_args`, `list_query`, `lookup`, `filters`, `response`, `error_mapper`), `src/core/security/` (`caller`, `access_control`, `pay_link_access_control`, `token_keys`, `password_rules`), `src/core/model_helpers/` (`model_fields`, `model_schema`, `payload_fields`, `validators`, `settings_validators`), `src/services/` (also `audit`, `metrics`, `structured_logging`, `rate_limit`, `tenant_alert`, `geocoding`, `address_calc`), `src/business_logic/` (grouped as above; `constants.py`, `patterns.py` at its root), `src/utils/` (only small dependency-free helpers: `utils`, `money`, `html_text`, `tenant_context`, `tenant_ids`, `tenant_time`). Helpers used only by scripts live in `scripts/lib/`. Where this file still says `src/utils/<name>`, find it by name under the folders above.
- **`src/utils/tenant_context.py`** — Per-request tenant (`ContextVar`). `get_current_tenant()` raises `TenantContextError` when none is set; `tenant_scope(tenant)` for scripts/tests (`scripts/lib/tenant_cli.py`'s `script_tenant_scope(tenant_id)` wraps it for scripts with a `--tenant` flag). See "Multi-tenancy" below.
- **`src/services/email_service.py`** — SES-backed email sending (OTP, password reset, order notifications). Templates live in `src/email_template/`: `OTP.py`, `password_reset.py`, `password_reset_link.py`, `order_confirmation.py`, `order_updated.py`, `order_payment_received.py`, `customer_payment_receipt.py`, `inquiry_internal.py`, `inquiry_confirmation.py`. All order-related templates render flavor/customization selections under each line item using the `customizations[].summary` string from the order summary. **Every template returns `(plain_text, html)`** (including `OTP.py` and `password_reset.py`, which were plain text only) and **escapes every data value placed in HTML** with `escape_html` from `src/utils/html_text.py` (imported as `h`); plain text stays raw. New templates and new fields must do the same: escape inline when a fragment is built in a loop, otherwise rebind the variable just before the HTML f-string. Test: `tests/test_email_escaping.py`. See Phase 2 record 2.D20.
- **`src/models/`** — Data objects extending `BaseModel` (`src/core/base_model.py`), grouped by what they are used for: `catalog/` (item, category, customization group, discount, market), `customer/` (client, client credit, inquiry, waitlist entry), `sales/` (order, invoice, payment, payment claim, pay-link consumption), `inventory/` (stock count, stock movement), `tenant/` (tenant, its settings, slug and API keys, staff users, user claims, sessions, login attempts, audit events); `address.py` and `constants.py` are shared by all and stay at the root. Each model defines its DynamoDB table schema (key_schema, GSIs) and implements `from_dict()` / `to_dict()` / `hydrate()`.

### Key Patterns

**Typed models, never opaque dicts** (owner rule, 2026-12-07): every nested or embedded structure is an explicit class with its fields declared in `__init__` and hand-written `to_dict()` / `from_dict()`, embedded in its parent the way `Order` embeds `OrderItem` (`src/models/sales/order.py`). Code reads attributes (`settings.tax.rate`), not dotted-path lookups or free-form dicts. Applies to tenant settings and to every new type. Typed so far (decision 2.D16): `TenantSettings` and its sections; `OrderItem.customizations` → `OrderItemCustomization` / `CustomizationSelection` (`.summary()` gives "A ×1, B ×2"); `InvoiceItem` (explicit fields, `from_dict`) with `InvoiceLineDiscount` / `InvoiceItemCustomization`, and `Invoice.discounts`; `Market.location` → `Address`, `extra_dates` → `MarketExtraDate`, `messages` → `MarketMessage`; `ItemOption` / `ItemSize` / `ItemImage` / `CustomizationGroup.choices` via `from_dict`; `Client.notes`, `Order.orderItems` / `ovverride` / `delivery_address`. Embedded lists convert with `typed_list(cls, values)` (`src/core/model_helpers/model_fields.py`). Fields that handlers assign with `setattr()` from request bodies (`Item.options/sizes/images/customization_groups`, `Market.location/extra_dates/messages`) are properties whose setters convert dicts, so the object stays typed after an update. Deliberately not typed: `Payment.transaction_gateway_detail` (the gateway's own response, kept for audit), `Item.combo_items` (no defined shape, nothing reads it), and the computed order-summary line dicts (responses, not stored models).

**Exceptions and validators** (owner rule, 2026-12-07): exception classes live in `src/exceptions/`, grouped `request/`, `tenant/`, `sales/`, `customer/`, `framework/` (one module per area), all deriving from `NhBaseException` (`src/core/base_exception.py`, formerly `AppError`; renamed so it never reads as Python's own `BaseException`), and are imported as `from src.exceptions import X` — don't define new exception classes inside models, services or business logic. Field validators for typed models live in `src/core/model_helpers/settings_validators.py`, imported as `from src.utils import settings_validators as check` and referenced in `RULES` (`check.email`, `check.decimal(0, 1)`); model files hold only the model classes. Other shared helpers: `src/core/model_helpers/model_fields.py` (`to_iso`, `parse_datetime`, `to_str`, `optional_int` for `to_dict`/`from_dict`), `src/core/model_helpers/validators.py` (`is_valid_email`, `is_valid_phone_number`), `src/utils/tenant_ids.py` (`validate_tenant_id`, raises `TenantIdError`). Don't define helper functions (module-level or nested inside `to_dict`/`from_dict`) in model files.

**Request/Response**: Always use `success_response(message, data, status_code, pagination=None)` and `error_response(message, status_code)` from `src/core/api/response.py`. `ok(data=None, message="OK", pagination=None)` (200) and `created(data=None, message="Created")` (201) are shorthands for `success_response` with the data first; prefer them in new code. Both return consistent `{"message": ..., "data": ...}` JSON. `error_response` also puts `"data": null` in the body and takes extra keys (`error_code=`, `missing=`...) that sit beside them. **Never call `jsonify` in a handler, hook or error handler, and always `await` both helpers**: `tests/test_response_shape.py` scans the source for both and fails the build otherwise. The one exception is `GET /api/health` (`{"status": "ok"}`). Paginated responses include a `"pagination"` key alongside `"data"`.

**Handlers, versions and the route manifest** (`docs/new/BASE_HANDLER_SPEC.md`, "As built"): blueprints are no longer registered by hand in `quart_app.py`. `RouteRegistry.mount(app)` (`src/core/api/route_registry.py`) reads `src/config/route_manifest.json`, finds every Blueprint in `src/handlers` and mounts it at `/api/<version>/<prefix>` for every version listed, plus the unversioned `/api/<prefix>` while `legacy_alias.enabled`. A blueprint with no manifest entry (or a manifest entry with no blueprint) stops startup; add a new blueprint's prefix to the manifest. The manifest is read once per container (`TTLCache`, `src/services/cache.py`). `check_api_key()` strips `/api/vN` before looking a route up (`RouteRegistry.normalize`), so `route_roles.py`, `ECOM_ALLOWED_ROUTES` and the console tables are still keyed by the version-less rule. New handlers can be an `NhBlueprint` (`src/core/api/nh_blueprint.py`: `route()` takes optional `role`, `ecom`, `fields`, `operation`, `since`, `until`) or a `BaseHandler` (`src/core/base_handler.py`: the five standard routes from `model`, `dao` and **required** `create_schema`/`patch_schema`/`response_schema`; schemas are `src/core/api/schema.py`, list search/sort/paging is `src/core/api/list_query.py`). Return `ok(data)` / `created(data)` from `src/core/api/response.py`. Existing blueprints are untouched until ported one by one.

**Every business handler is mounted** (categories, discounts, markets, delivery, order tracking, clients, invoices, payments, orders, preorders, items, analytics, notifications, pay-link, plus users, tenants, audit) (`docs/new/CATEGORY_BASE_HANDLER.md`, `docs/new/DISCOUNT_BASE_HANDLER.md`, `docs/new/MARKET_BASE_HANDLER.md`): `category_management` is the first `BaseHandler` (`CategoryHandler`), `discount_management` the second (its legacy URLs `/activate`, `/deactivate`, `/search` are aliases; `DELETE /delete` is soft now; `/lookup?code=` is an alias of `GET /code/<value>` whose value is read from `?code=`, 410 when inactive); `market_management` the third (typed nested `location`/`extra_dates`/`messages`, `/active` and `/available-dates/<id>` kept as endpoints, no delete); `delivery_management` and `order_tracking` are service endpoints (`NhBlueprint` + `Schema` + business logic, no model: `docs/new/DELIVERY_TRACKING_HANDLERS.md`, how-to in `docs/HOWTO/HOWTO_CREATE_HANDLER.md`); `admin_management` was dropped (it only answered `410`, `/api/admin/*` is `404`); `client_management` and `invoices_management` are `BaseHandler`s and `payment_management` a `BaseHandler` whose only standard verbs are `list`/`get` (a payment is written through `/create`, `/refund/...`, `/cancel`, `/failed`, `/redeem-credit`, all over `PaymentLogic`; `docs/new/CLIENT_INVOICE_PAYMENT_HANDLERS.md`) — a handler's `list_params` names the query parameters its own `list_records` reads (`?include_merged`, `?from`/`?to`) so every other unknown filter is still a 400, and `dump_one(record)` shapes a single record read (clients add `duplicate_hint`); `PaymentRejectedError` is an `NhBaseException`; the last six (orders, preorders, items, analytics, notifications, pay-link) were ported 2026-12-14 and `unmounted` in `route_manifest.json` is empty again: `order_management` is a `BaseHandler` over `order_service.py` (`docs/new/ORDER_PREORDER_HANDLERS.md`), `preorder_management` and `analytics` are service endpoints, `item_management` a `BaseHandler` (`docs/new/ITEM_HANDLER.md`, `docs/new/ANALYTICS_HANDLER.md`), `notification_management` a `BaseHandler` over inquiries and `pay_link_management` a service blueprint (`docs/new/PAY_LINK_NOTIFICATION_HANDLERS.md`); to take a blueprint out of service, move its entry from `blueprints` to `unmounted`. `ROUTE_MANIFEST_PATH` (env var) loads another manifest; the legacy test suites set it to `tests/route_manifest_full.json`. **Standard verbs, one vocabulary:** `list`, `get`, `create`, `update` (PUT, partial), `delete` (soft: `status = "deleted"`), `purge` (hard, opt-in, role ADMIN, audited with the delete in one transaction, `before_purge()` can refuse), and `find` (`GET /<field>/<value>`, the one read-by-field route: the key plus the fields in `lookups = {field: Lookup(index, unique)}`; `get` = `GET /id/<value>` is its alias with the field fixed to the key — aliases are `NhBlueprint.route(..., aliases=[Alias(rule, defaults)])`: same view, own route entry, inherited role/operation/`cacheable`, `alias_of` in the spec, duplicates refused; scalar equality, or for a list field one value / several comma-separated / `?exact=true`). Operation ids are `<resource>.<verb>`. The manifest's `deletes` map states which DELETE route is soft or hard and startup fails if it disagrees with the handler (`delete_modes()`). **Reads look in the cheapest place first:** the tenant's cached list, then the record's key, then the field's GSI, then a scan (`BaseHandler.find_by`/`records`); the manifest's `cacheable` list names the GET routes (by real rule, e.g. `GET /api/categories/<field>/<value>`) that may use the cached list, **only while the tenant has an active staff session** (`ActiveSessions`, per container); they answer `X-Cache: hit|miss|bypass`; the list is not cached above `CACHE_SCAN_MAX_RECORDS` (2000) or when the tenant's TTL is 0. **Writes keep the cache in step instead of dropping it** (`BaseDAO._after_write`/`_after_remove` for tenant tables: the record as a read would return it, `read_back`, goes into its own entry and into the cached list in place, expiry not extended; a failure drops the entries and never fails the write); the tenant's last session ending drops the list; platform tables keep drop-on-write. Category writes answer `201` on create and refuse unknown body fields (`400 VALIDATION_FAILED`). **Bulk verbs** (opt-in via `exposes`, MANAGER, never storefront): `bulk_create` (`POST /bulk-create`), `bulk_update` (`PUT /bulk-update`), `bulk_upsert` (`PUT /bulk-upsert`, matches on `upsert_key`, a unique lookup), `bulk_delete` (`DELETE /bulk-delete`, soft, listed in `deletes`); partial success with `errors[]`, at most `BULK_MAX_ENTRIES` (200) entries, every entry parsed before any write, the schema passed as a parameter (`bulk_create_records(entries, schema=...)`, defaults `bulk_create_schema`/`bulk_update_schema`/the single-verb schema). **Optimistic concurrency:** single-record answers carry `ETag` (= `updated_at`); `PUT /update/<id>` with `If-Match` is saved by one conditional write (`BaseDAO.save_if_unchanged`) or answers `412 VERSION_CONFLICT` (`data.current_etag`, `data.current`); `require_if_match = True` on a handler gives `428 IF_MATCH_REQUIRED` without it; a bulk entry sends `if_match` in its body. **Version stamp** (`CACHE_VERSION_STAMP`, default off): each write to a cached tenant table bumps `Tenant.data_versions[table]` (one extra write, one per bulk request via `BaseDAO.deferred_stamp()`); a container whose cached entries were loaded at an older counter drops the table's cache before its next cached read, so another container's write is seen at once instead of after the TTL. **Schemas are derived from the model** (`src/core/model_helpers/model_schema.py`): `create_schema`/`update_schema`/`response_schema` are built from the model's annotated `__init__` unless the handler declares them; a handler states only `field_rules = {field: Field}` (and `bulk_update_rules`, `readonly`, `hidden`, `show`) where it differs — annotate model constructors (`name: str = None`) so types are known; a parameter with no default is required on create; the response hides `tenant_id` and secret-looking names. **Alternative methods:** a verb's `paths` entry may name several HTTP methods (first = canonical); `update`, `bulk_update`, `bulk_upsert` answer to PUT **and POST** by default for callers that can't send PUT/PATCH; reads and deletes keep one method; each method is its own route in `route_roles.py`. Step-by-step guides live in `docs/HOWTO/` (index: `docs/HOWTO/README.md`). Postman: `docs/HOWTO/HOWTO_POSTMAN.md` (`scripts/postman_env.py` fills the environment, `scripts/build_postman.py` regenerates the collections). Writing a handler: step-by-step `docs/HOWTO/HOWTO_CREATE_HANDLER.md`, reference `docs/new/BASE_HANDLER.md`; details: `docs/new/CATEGORY_BASE_HANDLER.md`.

**Versions, deprecation and errors** (`docs/new/API_VERSIONING.md`): `ApiLifecycle.install(app)` (`src/core/api/api_lifecycle.py`) adds the `Deprecation` / `Sunset` / `Link` headers for deprecated versions and routes, answers `410` (`API_VERSION_SUNSET` / `API_ROUTE_RETIRED`) once a version's sunset date is reached or a route's `until` is, `404` for a route that begins in a later version, and serves `GET /api/versions`; dates and per-route entries live in `route_manifest.json` and are validated at startup. Raise an `NhBaseException` subclass (`NotFound`, `Conflict`, `Forbidden`, `Gone`, `RuleViolation`, `ValidationFailed`, `RateLimited`; `AuthError` is one too, `src/exceptions/request/request_exceptions.py`) anywhere under a route and `install_error_mapper(app)` turns it into the standard response; no `try/except` needed. `check_api_key()` uses the `role` and `ecom` an `NhBlueprint` route declares and falls back to `route_roles.py` / `ECOM_ALLOWED_ROUTES` for routes that declare nothing; a route declared in both must agree (`tests/test_route_roles.py`). A deployed `ECOM_ALLOWED_ROUTES` env var replaces the built-in list wholesale, so it must include `GET /api/versions`.

**Authentication**: Global `check_api_key()` `before_request` hook in `quart_app.py` validates the `X-API-KEY` header on every request and resolves it to **one tenant** (see "Multi-tenancy" below). Endpoints at `/api/health` and `/` are exempt. There is no per-route auth decorator: access is decided in `check_api_key()` (tenant keys by scope, the shared console by session token and the route -> role table; see "Staff authentication" below).

Each tenant has its own keys, stored hashed in the `TenantApiKeys` table, each with a scope: `admin` (unrestricted within its tenant) or `ecom` (the storefront, restricted to `ECOM_ALLOWED_ROUTES`, resolved in `src/config/config.py` — anything not on that list returns `403`). A route reachable by the storefront must be added to that allowlist explicitly; it is default-deny, not default-allow. **Per tenant** (decision 2.D17): the routes a tenant's ecom key may call are the platform default + `settings.api_access.ecom_allow` − `settings.api_access.ecom_deny`, computed in `check_api_key()` by `ApiAccessSettings.ecom_routes()`. A tenant can never be granted a route on the platform never-list (`ECOM_NEVER_ALLOWED_ROUTES` / `ECOM_NEVER_ALLOWED_PREFIXES` in `config.py`: the pay-link and order-link token mint endpoints, `POST /api/setup-db`, everything under `/api/users/`, `/api/admin/`, `/api/platform/`): rejected when the settings are validated and removed again at request time. `g.api_scope` (`"admin"` or `"ecom"`) and `g.tenant` are set by `check_api_key()` and read downstream. A third, env-only key, `X_API_KEY_PLATFORM`, reaches only routes under `/api/platform/` (scope `"platform"`, no tenant); tenant keys never reach those routes. A fourth, env-only key, `X_API_KEY_CONSOLE`, belongs to the shared admin console (`nahoana-tenant-admin`): see "Staff authentication" below.

### Audit log (roadmap Phase 4B — implemented; record `docs/multi-tenancy/PHASE_04B_AUDIT_LOG.md`)

The backend writes every record itself, append-only, into `AuditEvents` (tenant table) or, for events with no tenant (unknown or suspended workspace), `PlatformAuditEvents` (`src/models/tenant/audit_event.py`; `event_id` = UTC timestamp + random, so a time window is a key range via `query_key_range()`). Both have a `ttl` (`AUDIT_RETENTION_DAYS`, 400); `BaseModel.create_table` enables TTL for any model with `ttl_attribute`. **Who is calling** is `Caller.current()` (`src/core/security/caller.py`: `kind` STAFF / TENANT_ADMIN_KEY / ECOM_KEY / PLATFORM_KEY / CONSOLE_PUBLIC, `acts_as_admin`, `is_staff`, `is_storefront`, `role`, `at_least()`); handlers never read `g.api_scope` or `g.role` themselves, and `order_access_allowed()` / `validate_pay_link_token()` take a `Caller` (the legacy scope string still works). **Several records and their events that must change together** (the refund cascade, invoice reconcile) are written with `transact_save([(dao, record), ...], *audit.op(event))` (`src/core/base_dao.py`, at most 100 items). **Business writes are audited** (`docs/AUDIT_COVERAGE_REQUEST.md`): every `BaseHandler` create/update/soft delete/purge goes through `save_audited()` (record + event in one transaction; `audit_verbs`, `audit_hide`, `audit_mask` per handler; an endpoint a handler adds calls it too), so a new handler gets `record_created/updated/deleted/purged` for free. Business logic that has a richer event writes it by hand with `audit.save(dao, obj, type, target_type, target_id, changes)` (orders: `order_service.save_audited`; items: `audit.save_changed`). Write through `src/services/audit.py`: `audit.build(AuditType.X, target_type=, target_id=, changes=[audit.change(...)])`, then either put `audit.op(event)` in the same `transact_write` as the action (`BaseDAO.save_with(obj, *ops)`, `PaymentDAO.save_with_claim(payment, *ops)`, `_write` in `user_logic`) or `audit.record()` / `record_quietly()` when there is no state change (refusals use the quiet one: the generic answer must not change). Never store a password, OTP, reset code, token or gateway secret: `audit.change()` refuses fields named like one; an unknown username is stored only if it looks like a username (`safe_username`), else as a short hash. Reads go through `AuditLog` / `PlatformAuditLog` (`src/dao/tenant/audit_log_dao.py`, not `BaseDAO`s: no save or delete). `GET /api/audit/events`, `/events/export` need a SUPER_ADMIN staff session (route table plus a handler check; a tenant key has no user and gets `403`), `from`/`to` required, at most `AUDIT_MAX_WINDOW_DAYS` (30) apart (`400 WINDOW_TOO_LARGE`); reading and exporting are themselves recorded first. `GET /api/platform/audit/events` (platform key) reads the tenant-less events. Wired: authentication, passwords, users, payments, audit access. **Not wired until the handler pass** (they need the unit of work; flagged in `docs/HANDLER_UPDATE_BACKLOG.md`): refunds, store credit, invoice status, order cancel / status / edit, partial-payment setting, tenant changes. A new action that changes money or access must write its audit record in the same transaction.

### Handlers are updated in one pass, later (owner, 2026-12-09)

There is no customer yet, so a handler may be left inconsistent or broken while a phase is built. **Do not rewrite handlers phase by phase**: flag them in `docs/HANDLER_UPDATE_BACKLOG.md` (a row per handler and what it needs) unless the edit is needed for the code to run. All handlers are updated together after the last phase to the one schema and template in `docs/new/API_HANDLER_STANDARD.md` and `docs/new/BASE_HANDLER_SPEC.md` (drafts until the owner decides S1-S7). New handlers written before then follow that draft where practical.

### Staff authentication (roadmap Phase 4, steps 4.2-4.7 — implemented; record `docs/multi-tenancy/PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md`)

`check_api_key()` has a console branch. `X_API_KEY_CONSOLE` alone reaches only `CONSOLE_PUBLIC_ROUTES` (`src/config/route_roles.py`: login, verify-otp, resend-otp, forgot-password, reset-password, `GET /api/tenants/public/<slug>`); `forgot-password` and `reset-password` also accept the account's email in their `username` field (a value containing `@`; contract V2-0.0.11 / V2-0.0.12); those handlers resolve the tenant themselves from `tenant_slug` (`auth_logic.resolve_tenant()`, fresh read, unknown and suspended look the same). Every other console call also needs `Authorization: Bearer <opaque token>`, validated by `auth_logic.validate_access_token()` on **every call with no caching** (session, user and tenant reads are consistent reads): token hash in the platform `StaffSessions` table, not revoked/expired, tenant active, user active. **Tenant and role come from our own records**, never from the request. A valid staff call runs with `g.api_scope = "admin"` (admin-equivalent inside its tenant, so every existing `== "admin"` check keeps working) plus `g.user`, `g.role`, `g.session`; `user_logic.Actor.from_request(g)` is the caller for the guards (`None` for a tenant admin key/script: guards don't apply). Tenant keys are refused (`403`) on console-only routes (`CONSOLE_PUBLIC_ROUTES`, logout, token/refresh, update-password).

- **Route -> minimum role** (`src/config/route_roles.py`, `ROLE_TABLE` + `PREFIX_ROLES`): enforced in `check_api_key()` for staff sessions only; an unlisted route is refused (`403 ROLE_FORBIDDEN`). **A new route must be classified there**: `tests/test_route_roles.py` fails on an unclassified route or a stale entry. Storefront/platform routes are listed in `NON_STAFF_ROUTES` (never for staff). Entries marked "to confirm" await `nahoana-tenant-admin`.
- **Handler-level rules** (not expressible per route): `PATCH /orders/status/<id>` lets a VIEWER advance only to one of `get_next_statuses(order.status)`, never `Canceled`; `GET /stats/dashboard` drops `total_revenue`, `revenue_recognition`, `top_items`, `revenue_by_period`, `total_clients` for a VIEWER; below ADMIN a user reaches only their own account (`user_logic.check_self_or_admin`).
- **User rules** (`src/business_logic/tenant/user_logic.py`): no granting a role above one's own, no acting on a user ranked above oneself, no changing one's own role or status, a tenant always keeps one active ADMIN (`LAST_ADMIN`, `409`), bulk create/update per entry. Role/status/MFA change, password reset/change, delete and reactivation end the user's sessions (`StaffSessionDAO.revoke_all_for_user`).
- **Uniqueness**: `UserClaims` tenant table, `email#<lower>` / `username#<lower>` claim rows written in the same `transact_write` as the user (`PaymentClaims` pattern); email trimmed + lowercased on write and lookup, username case-insensitive, stored as typed; a deleted user keeps its claims (reactivation only); an email/username change moves the claim in one transaction. Legacy users need `scripts/backfill_user_claims.py` once per environment (lookups fall back to the old indexes meanwhile).
- **Sessions**: opaque 256-bit token, SHA-256 stored; access 30 min, refreshed by `POST /users/token/refresh` when within 10 min of expiry, never past 4 h from login; challenge token 5 min (OTP only, 5 attempts, 3 resends); `StaffSessions` / `AuthAttempts` have a DynamoDB TTL attribute (`ttl`), enabled by `create_table` best-effort. OTP is required when `mfa != none` and always for SUPER_ADMIN.
- **Lockout and limits** (`config["STAFF_AUTH"]`, env `STAFF_*`): per user 5 failures in 15 min lock the login 15 min (atomic `update_item`: conditional reset-if-stale, else `ADD`; fields `failed_login_count`, `failed_window_start`, `last_failed_login_at`, `locked_until`, `last_login_at`); per IP 50/15 min (`X-Client-IP`, trusted) and per workspace+username 5/15 min (hashed key, unknown usernames count) for forgot/reset, via `AuthAttemptDAO.hit()` (`429 RATE_LIMITED`, `Retry-After`). Unknown usernames count only toward the IP limit. `POST /users/<id>/unlock` and `/revoke-sessions` (ADMIN).
- **`sort_order` gate** (`require_feature_for_field`, `ignore_field_unless_feature` in `src/business_logic/tenant/features.py`): off -> the two bulk-update (reorder) routes answer `403 FEATURE_DISABLED` if the body carries `sort_order`; create / bulk-create / create-item-option drop it so the append-to-end default applies; plain update routes are deliberately not gated (an edit form round-trips the field, and an option's stored value would be erased by stripping it).
- **`order_self_service_mode`** caps the scope `GET /orders/<id>/link-token` mints (`SELF_SERVICE_SCOPE_CEILING` in `src/business_logic/tenant/features.py`: `staff_only` read, `pay_only` pay (the default), `full_self_service` full); the response carries the effective `scope`.
- **Going live:** every production setting (Lambda, env vars, IAM, DynamoDB, SES, CloudWatch, tenant provisioning, consumers) is listed in `docs/PROD_GO_LIVE_CONFIGURATION.md`; keep it in step when a new env var, AWS call or table is added.
- **Observability and limits (Phase 6, `docs/multi-tenancy/PHASE_06_OBSERVABILITY_AND_LIMITS.md`):** logs are JSON lines tagged with `tenant_id`, `api_scope`, `request_id` (`src/services/structured_logging.py`; keys, bearer tokens and `X-*` credentials are masked; `JSON_LOGS=false` keeps plain text). `begin_request` / `enforce_rate_limit` / `record_request_metrics` hooks in `quart_app.py` set the request id (`X-Request-Id`, echoed on every answer), apply the per-tenant limit (`src/services/rate_limit.py`: one-minute window per tenant and scope in `AuthAttempts`; `429 RATE_LIMITED` + `Retry-After`; fails open when the counter is unreadable) and emit metrics. `src/services/metrics.py` writes CloudWatch Embedded Metric Format lines (namespace `Nahoana/TenantDb`, dimensions `TenantId` and none): `Requests`, `Errors`, `Latency`, `RateLimited`, `OrdersCreated`, `PaymentsCreated`, `EmailsSent`, `EmailsFailed`, `EmailsCapped`, `TenantMismatch`. Constructing a `TenantMismatchError` always logs critical and emits `TenantMismatch`. Limits are stored per tenant in the `limits` settings section (`LimitSettings`, `0` = none): `provision_tenant.py` writes the platform defaults (`config["LIMITS"]`: env `LIMIT_ADMIN_REQUESTS_PER_MINUTE` 600, `LIMIT_ECOM_REQUESTS_PER_MINUTE` 300, `LIMIT_EMAILS_PER_DAY` 500, `LIMIT_STAFF_EMAILS_PER_DAY` 100, `LIMIT_GEOCODES_PER_DAY` 2000; staff sign-in emails are counted against their own daily cap via `send_email(..., staff=True)`, and `geocode_address()` raises `ValueError` past the daily lookups so callers fall back to the default delivery fee) into every new tenant, `scripts/tenant_settings.py --tenant <id> fill-defaults` does it for an older one, and a field still unset is read with the platform default. `EmailService.send_email(..., capped=False)` skips the daily cap (staff sign-in emails). Alarms: `deploy/cloudwatch/alarms.yaml` (not applied from this repo).
- **Tenant lifecycle (Phase 7, `docs/multi-tenancy/PHASE_07_TENANT_LIFECYCLE.md`):** `src/handlers/platform/platform_tenants.py` (blueprint `platform_tenants`, `/api/platform/tenants`, platform key only, in `NON_STAFF_ROUTES` and the route manifests): list, get, `suspend` / `reactivate` (idempotent, saved with an audit event in the tenant's own log and a copy in the platform log), issue a key (plaintext in the `201` answer once) and revoke a key (`409` for the last active key of a scope unless `allow_last`), `export`, `offboard` and `delete`. **Operators (Option B, `docs/multi-tenancy/TENANT_LIFECYCLE_DESIGN.md`, `docs/HOWTO/HOWTO_PLATFORM_OPERATORS.md`):** an operator is a SUPER_ADMIN user of the operator tenant (the fixed constant `OPERATOR_TENANT_ID = "nahoana"` in `src/models/constants.py`, deliberately not configurable; read it as `constants.OPERATOR_TENANT_ID`; provision it and create the first operator before any `/api/platform` call except `setup-db`); the last active SUPER_ADMIN there can't be disabled, deleted or demoted (`409 LAST_OPERATOR`, `_check_keeps_an_operator()` in `user_logic.py`; spec `docs/OPERATOR_TENANT_PROTECTION_REQUEST.md`; staff sign-in how-to `docs/HOWTO/HOWTO_STAFF_AUTHENTICATION.md`, Postman `postman/nahoana-tenant-db.auth.collection.json`); every platform call needs the platform key **and** that user's staff bearer (`validate_operator()` in `src/business_logic/tenant/platform_access.py`, run by `_authenticate_operator()` in `quart_app.py`; `401`/`403 OPERATOR_FORBIDDEN`). Only `POST /api/platform/setup-db` stays key + typed `X-Platform-Operator` header (`400 OPERATOR_REQUIRED`), because no operator exists before tables. The console key + operator bearer reaches only `CONSOLE_OPERATOR_ROUTES` (list, get, `enter`). `POST /api/platform/tenants/<id>/enter` opens a synthetic SUPER_ADMIN `StaffSession` (`operator`, `operator_user_id`, `entry`; user `platform:<entry>`, no stored user, can't change password) for a support entry from `PLATFORM_SUPPORT_ENTRIES` (JSON list `{id, name}`; default `nahoana-support`); suspended/offboarding tenants are read-only (`session.read_only`, `403 TENANT_READ_ONLY`), deleted refused, the operator tenant can't be suspended/offboarded/deleted/entered; disabling the operator or removing the entry ends entered sessions. Audit events carry `actor_kind` `PLATFORM_OPERATOR` and the verified `operator`. **The tenant's clock:** "now" and "today" for the business (market cutoffs, the no-past delivery-date rule, the day in order numbers, analytics buckets) come from `src/utils/tenant_time.py` (`tenant_now()`, `tenant_today()`, `to_tenant_local()`), using `settings.locale.timezone`, never `datetime.now()` and never the customer's zone (spec `docs/TENANT_TIMEZONE_AND_UNITS_REQUEST.md`, 5.D9). Units are SI only (km, m, cm, kg), not configurable (5.D10). **Tenant writes are optimistic-locked:** `TenantDAO.save()` / `save_with()` write only if `config_version` is still the one read, else `TenantVersionConflict` (`409 TENANT_VERSION_CONFLICT`); read with `get_fresh` before changing a tenant (spec `docs/TENANT_LOCK_AND_PAYLOAD_GATES_REQUEST.md`). **Caller recording:** every audit event (tenant and platform) now carries `actor_kind` (from `Caller`) and `operator`, and platform reads write `platform_read` (`src/services/audit.py`: `platform_operator()`, `_caller_fields()`). **Rotation:** keys show `age_days` / `rotation_due` after `LIFECYCLE["KEY_ROTATION_DAYS"]` (90, env `KEY_ROTATION_DAYS`); nothing is forced. **Offboarding** (`src/business_logic/tenant/tenant_lifecycle.py`): `offboard` exports every table's tenant partition as JSON lines plus `_tenant.json` and `manifest.json` (last) to `OFFBOARDING_BUCKET` (default `nahona-db-tenant-offboarding`, SSE-S3 or `OFFBOARDING_KMS_KEY_ID`), then sets status `offboarding` (inactive: keys and staff stop), `delete_after` = +`OFFBOARDING_RETENTION_DAYS` (90); a failed export changes nothing (`502 EXPORT_FAILED`); `delete` needs `{"confirm": tenant_id}`, the `offboarding` status, the end of retention and the manifest still in the bucket, deletes only that tenant's partition, keys and sessions, keeps the registry row as `deleted` with settings cleared, and records `tenant_deleted` in the platform log only. Bucket and role policies: `deploy/s3/*.json` (not applied by this repo; see `docs/PROD_GO_LIVE_CONFIGURATION.md`). Not built: PITR on table creation, restore procedure, migration runner, create/settings through the API. Tests: `tests/test_platform_tenants.py`.
- **`X-Tenant-Config-Version`**: `after_request` in `quart_app.py` adds it to every response made as a tenant (fresh value on staff calls, cached on key calls), so `nahoana-tenant-admin` refetches `/api/tenants/current` only when it changes.
- **Password rules** (`src/core/security/password_rules.py`, `PASSWORD_TOO_WEAK` with `data.reasons`): 12-128 characters, not equal to username/email, not on a common-password list.
- **Slug**: `Tenant.slug` (default = tenant ID; `TenantSlugs` claim table, `TenantSlugDAO.claim()`), `Tenant.config_version` (incremented by `TenantDAO.save`). `GET /api/tenants/public/<slug>` (console key) and `GET /api/tenants/current` (`src/handlers/tenant/tenant_management.py`).
- **Feature gates**: `@require_feature("store_credit" | "partial_payment" | "customization")` (`src/business_logic/tenant/features.py`) -> `403 FEATURE_DISABLED` on the matching write routes. Rules inside business logic use `ensure_feature(name, message)`: **`multi_category`** (default off) refuses an item gaining a second category (`item_logic.ensure_multi_category`: only a change is refused, so an item already in several stays editable); **`shared_customization_groups`** (default off) refuses linking a group that already has another owner, an item (directly or through an option) or a category (`customization_library._ensure_not_shared`); a duplicate is the private-copy way out. `FeatureSettings.validate` refuses `shared_customization_groups: true` with `customization: false` in the same settings object. Tests that share groups or categories must switch the flag on (`set_flag`).
- **Partial-payment schedule** (`src/business_logic/sales/payment_schedule.py`, `docs/PARTIAL_PAYMENT_SCHEDULE_REQUEST.md`, contract 7.36): `settings.partial_payment.schedule` (percentages summing to 100) turned into instalment amounts for one invoice, derived on every read from the invoice total and `balance_due` (nothing stored), as `payment_schedule` on `GET /invoices/id/<id>`, `GET /invoices/order/<id>` and (narrow form) the pay-link read; `null` unless the order allows partial payment and `features.partial_payment` is on. An instalment is met when the amount paid reaches its *cumulative* target, never by counting payments. Enforced: `prep_gate_percent` (`order_service.change_status`, `Deposit Received` to `In Preparation`) and `min_order_value` (`order_service.check_partial_allowed`, on create and `PATCH /orders/<id>/partial-payment`). Not enforced on a payment: `min_deposit_percent` (a gateway has already charged), exposed as `minimum_deposit`. No due dates or reminders (a clock and a sender: the worker repo). **Due dates (7.37):** with `features.payment_due_dates` (needs `partial_payment`, refused by `FeatureSettings.validate` otherwise, and the schedule is null without partial payment) each instalment gets `due_date` / `due_basis` / `overdue_from` / `overdue` / `days_overdue` and the schedule `overdue` / `overdue_amount`, estimated from `settings.partial_payment.due_days_before` (default `["order", 7, 2]`; `"order"` = the placing day, a number = days before `order.delivery_date`, never before the placing day; no `delivery_date` = `due_date: null`), judged against `tenant_today()`. Reminders and the cron job are a future release; the pre-charge amount check is built, see **Payment intent** below. Tests: `tests/test_payment_schedule.py`.
- **Payment intent** (`src/business_logic/sales/payment_intent.py`, `docs/PAYMENT_INTENT_MINIMUM_DEPOSIT_PROPOSAL.md`, contract 7.38): a recording step cannot refuse an amount (the gateway already charged), so the storefront first calls `POST /api/pay-link/<invoice_id>/intent {amount}` (ecom key + `X-Pay-Link-Token`; 422 `BELOW_MINIMUM_DEPOSIT` / `AMOUNT_NOT_ALLOWED` / `OVER_BALANCE` with the reason in `data`) and gets a signed, single-use, amount-bound token (`<exp>~<amount>~<nonce>~<hmac>`, tenant pay-link key, TTL `PAYMENT_INTENT_TTL_SECONDS` default 900; burn row = `PayLinkConsumption` keyed `intent#<invoice_id>`), sent back as `intent_token` on `POST /pay-link/<id>/payments`. Rule = `settings.partial_payment.intent_rule`: `minimum_deposit` (default: first payment >= minimum deposit, nothing above the balance, full balance always fine) or `instalment_or_balance` (also: the next instalment's amount or the whole balance). `assess()` never refuses at recording time: a payment that breaks the rule, or has a missing/forged/expired/mismatched/reused intent, is recorded with `Payment.needs_review`, `review_reason`, `intent_id` (+ `review_note`, `reviewed_at` on resolution) and the `PaymentNeedsReview` metric. Staff: `GET /api/payments/review`, `POST /api/payments/review/<id>/resolve {note}` (MANAGER, audited). A compliant charge without an intent is not flagged (older storefronts keep working); staff-entered payments are not checked. Front-end and admin console integration guide: `docs/PAYMENT_INTENT_INTEGRATION_GUIDE.md`. Tests: `tests/test_payment_intent.py`.
- **Operations features** (`docs/OPS_FEATURES_REQUEST.md`, V2-0.0.4; each behind its own tenant feature, all off by default, `403 FEATURE_DISABLED` when off: `bulk_order_status`, `order_board`, `market_hours`, `waitlist`): `PATCH /api/orders/bulk-status` (MANAGER, partial success via `order_service.change_status_many`); `GET /api/orders/prep-queue` and `PATCH /api/orders/<id>/prep-status` (`Order.prep_status` pending/in_prep/ready, separate from `OrderStatus`, `src/business_logic/sales/prep_queue.py`, feature `order_board`); `GET/PUT /api/markets/<id>/hours` (feature `market_hours`, `Market.weekly_hours`, `src/business_logic/catalog/market_hours.py`, storefront may read); waitlist (`src/models/customer/waitlist_entry.py`, `src/business_logic/customer/waitlist_logic.py`, table `Waitlist`, feature `waitlist`): `POST/GET /api/items/<id>/waitlist`, `POST /api/items/<id>/restock-notify`. `Waitlist` is a new tenant table: run `POST /api/platform/setup-db` after deploying. Test: `tests/test_ops_features.py`.
- **Inventory management** (`src/business_logic/inventory/inventory_logic.py`, `src/models/inventory/stock_movement.py`, `src/handlers/crud/inventory_management.py`, `docs/INVENTORY_MANAGEMENT_REQUEST.md`, guide `docs/INVENTORY_MANAGEMENT_INTEGRATION_GUIDE.md`, contract 7.39): tenant feature `features.inventory` (off by default; settings section `inventory`: `block_on_insufficient_stock`, `low_stock_alerts`, `alert_email`, `low_stock_threshold_default`, `draft_hold_days`, `count_signoff_by_other`; every flag and its rules: `docs/TENANT_FEATURE_FLAGS_REFERENCE.md`). An `ItemOption` with `track_inventory` has an append-only `StockMovement` ledger (table `StockMovements`, indexes `OptionIdIndex`, `OrderIdIndex`); `quantity_on_hand` is a cache written in the same transaction as the row (`ItemDAO.save_if_unchanged` with the movement as an extra op, retried), read-only through the API, changed only by `inventory_logic.record()`. `inventory_logic.sync_order(order)` makes the ledger equal what an order holds (sale rows, return rows for the difference, everything back when Canceled); it is idempotent and called from `order_service.save_audited` and the refund cascade in `payment_logic`, never fails the order (logs and emits `InventorySyncFailed`). With `block_on_insufficient_stock` the refusal is atomic (contract 7.40): `inventory_logic.reserve(order, previous)` runs before the order is saved, checks then decrements inside the conditional item write (`record(..., enforce_block=True)`), and `release()` gives it back if the save fails; `check_stock()` is only the friendly pre-check that names every short line. `order_service.release_stale_drafts()` (`POST /api/orders/release-stale-drafts`) cancels Draft orders untouched for `draft_hold_days` that hold tracked stock. **Stock counts** (`src/business_logic/inventory/stock_count_logic.py`, `src/models/inventory/stock_count.py`, `src/handlers/crud/inventory_count_management.py`, `/api/inventory/counts`, table `StockCounts`, `docs/INVENTORY_STOCK_COUNT_REQUEST.md`): a count records who counted and when; each variance is signed off by a signed-in staff user with a decision (write_off / lost / damaged / expired / theft / found / unrecorded_restock / count_error) that writes the movement (variance, not set-to-counted) in one transaction with the count line and the audit event. Tests: `tests/test_stock_count.py`, `tests/test_feature_flags_doc.py`. Turning tracking on needs `initial_quantity` (the opening `adjustment`; `prepare_options` / `finish_options` / `flush_seeds`, run by `ItemHandler.apply/build/save_audited`). Manual types only through the API (`sale`/`return` are written by orders). Low-stock is edge-triggered (`_crossed`). `Item.is_available` is a separate switch, not behind the flag: `build_items` refuses adding an unavailable item (422 `ITEM_UNAVAILABLE`) but keeps a line the order already holds. Tests: `tests/test_inventory.py`.
- Error codes: `ErrorCode` in `src/models/constants.py`; staff-auth refusals are `AuthError` / `UserRuleError` (`src/exceptions/tenant/auth_exceptions.py`) turned into responses by `auth_error_response()`. Emails to staff: `src/services/staff_email.py`.
- Left for later: record-level permissions (4.Q6), `nahoana-tenant-admin`'s confirmation of the route table and case rules.

### Multi-tenancy (roadmap Phase 1 — implemented)

Design: `docs/MULTI_TENANCY_REQUEST.md`; phases: `docs/MULTI_TENANCY_ROADMAP.md`.

**Planned, not built — per-tenant customer portal** (`docs/CUSTOMER_PORTAL_REQUEST.md`): customer accounts (verified-email OTP), a customer session credential (`Caller.kind = CUSTOMER`, ecom key + bearer, resolves to one tenant), `/api/me` routes with customer-safe responses and a per-handler ownership check (`404` on a miss), reorder, favorites, coupon wallet and household delegation, behind `features.customer_portal`. Needs a `Clients.EmailIndex` (Client has no GSI today). A cross-tenant account is deliberately out of scope; the doc's last section describes the path to one.

- **Tenant resolution**: `check_api_key()` hashes the key (SHA-256) → `TenantApiKeys` (`key_hash`, `tenant_id`, `scope`, `status`) → `Tenants` (`tenant_id`, `name`, `status`, `settings`, `legacy_token_secret`). Key and tenant must both be `active`, else `401`. Both DAOs are cached (60 s TTL, `src/services/cache.py`): a revocation or suspension takes effect within that. The tenant context is cleared at the start and teardown of every request.
- **Barrier 1 — shared tables, `tenant_id` in every key** (Phase 3 record 3.8 / P2, decision 3.D5): all tenants share one table per model per environment — `BaseModel.get_table_name()` = `TABLE_PREFIX` + `base_table_name` (e.g. `nh_test_Orders`); there is no per-tenant table and no `Tenant.table_prefix`. Models keep declaring only their own ID and indexes (`key_schema = order_id`, `CodeIndex` on `code`); `BaseModel` derives the physical schema for every tenant model: **partition key `tenant_id`, sort key the declared ID** (`table_key_schema()`), and every index becomes **`tenant_id` + its declared attribute** (`table_indexes()`; a declared second attribute such as `status` becomes a filter). A tenant model must declare a one-attribute key (`PayLinkConsumption` uses `consumption_key` = `<invoice_id>#<exp>`). `dynamodb_service` adds the current tenant's id to every key, index query, scan and delete (`table_key()`, `_index_query_kwargs()`): a `scan()` is a query on the tenant's partition, so it never reads other tenants' records, and two tenants can hold the same ID, discount code, SKU, email or gateway transaction number without colliding. Platform models set `tenant_scoped = False` and keep their declared key. Every write goes through `_prepare_item()` in `dynamodb_service.py`, which also drops an **index** key attribute whose value is `""` (e.g. an item with no SKU): DynamoDB rejects an empty string in any key attribute, so the record is simply left out of that sparse index; the table's own key attributes are never dropped (3.D9). Always pass the **model class**, never a table-name string, to `dynamodb_service` functions — a string bypasses both barriers.
- **Barrier 2 — `tenant_id` on every record**: `dynamodb_service` stamps `tenant_id` from the context on every write (`put_item`, `put_item_if_absent`, `transact_put`) — never from the payload — and checks it on every read (`check_tenant_items()`), raising `TenantMismatchError` (logged critical) for any other value. A write whose item already names another tenant is refused the same way. `tenant_id` is also **visible on every tenant model** (owner decision 1.6, superseding 1.D2): each tenant table model sets `self.tenant_id = self.current_tenant_id()` in `__init__` and returns it in `to_dict()`, so it appears in API responses. It is never read from a payload (`from_dict()` ignores it) and is set-once (`BaseModel.__setattr__` ignores a change, so handlers that `setattr()` request-body keys can't re-home a record). New tenant table models must follow the same pattern. Constructing one needs a tenant context; code running in a plain thread must copy the context (`contextvars.copy_context().run`). A record with no `tenant_id` is always refused. No DAO calls DynamoDB directly (3.D4); the one raw read left, `BaseDAO.batch_get`, builds its keys with `table_key()` and passes items through `check_tenant_items()`.
- **Fail closed**: tenant data with no tenant in context raises `TenantContextError`. `BaseDAO` re-raises `TenantContextError` / `TenantMismatchError` unwrapped (its other errors are wrapped in a plain `Exception`).
- **DAO tenant guard** (decision 1.D13): every public `BaseDAO` method starts with `require_tenant_id()`, which raises `TenantNotSetError` (a `TenantContextError`, naming the DAO) when a tenant-table DAO is called with no tenant — before any table or cache is touched. The tenant is **never a DAO argument**: it comes from the authenticated request or `tenant_scope()`, so a handler can't pass one taken from a payload. `create`/`save`/`create_if_absent`/`save_with_claim` also refuse a model whose `tenant_id` is another tenant's (`_check_owner`). Every public method a tenant DAO defines (in `BaseDAO` or a subclass) calls `cls.require_tenant_id()` explicitly in its own body, even when it only delegates to another guarded method; `check_every_dao_method_guards_explicitly` in `tests/test_typed_models_and_dao.py` fails if one doesn't. Every DAO class declares `requires_tenant = True` (tenant table) or `False` (platform table) in its own body; `BaseDAO.__init_subclass__` raises `TypeError` when a DAO doesn't declare it or the value doesn't match `model_cls.tenant_scoped`, so a new DAO can't silently skip the check. DAOs with no methods of their own (`ClientDAO`, `CategoryDAO`, `DiscountDAO`, …) get the check from the inherited `BaseDAO` methods. Platform DAOs (`TenantDAO` in `src/dao/tenant/tenant_dao.py`, `TenantApiKeyDAO` in `src/dao/tenant/tenant_api_key_dao.py`) declare `False` and need no tenant.
- **Deletes**: `dynamodb_service.delete_item` (used by `BaseDAO.hard_delete`) deletes by the physical key, which includes the current tenant's id: another tenant's record with the same ID is a different item and is never reached; deleting a missing key is a no-op. `hard_delete` also invalidates the cache entry. There is no delete path on the models (`BaseModel.delete_item` was removed).
- **IDs** (`generate_object_id()`) use `base_table_name`, so an ID never reveals its tenant or environment (`clients_ab12cd`).
- **Caches**: `get_table()`'s `_table_cache` holds table handles only (no data). The read cache (`src/services/cache.py`, decisions 1.D14 and P5, for DAOs with `cacheable = True`: Item, Category, Market, Tenant, TenantApiKey) is **one dictionary per owner** (`get/set/invalidate(owner, table, id)`; owner = tenant id, or `platform` for the platform tables — `platform` is a reserved tenant id), so two tenants' entries with the same table and ID never collide, and `clear(owner)` drops one tenant's whole cache. It also: re-checks the cached model's `tenant_id` against the current tenant on every hit (`BaseDAO._cache_get`, `TenantMismatchError` + entry dropped on mismatch); caps each owner at `CACHE_MAX_ENTRIES_PER_OWNER` and the whole cache at `CACHE_MAX_ENTRIES` (when full, the least recently used owner's oldest entries go first), so one tenant can only evict its own entries; removes expired entries when read or when space is needed; and stores/returns **deep copies**, so a handler that changes a returned model without saving can't affect the next request. Invalidation is per container: a write clears the entry only in the container that made it, and `scripts/` writes clear none, so other warm containers can serve the old value for up to `CACHE_TTL_SECONDS` (60 s) — this bounds how long a settings change, key revocation or tenant suspension takes to apply everywhere.
- **Scripts** take `--tenant <tenant_id>` (`script_tenant_scope()`); there is no default tenant.
- **Per-tenant link-token keys** (Phase 2): pay-link and order-view tokens are signed with `HMAC(master, "nahoana-tenant-token-key:" + tenant_id)` (`src/core/security/token_keys.py`), so a token minted for one tenant never verifies for another. A tenant flagged `legacy_token_secret` signs with the raw master secret (Sweet Vanilla's live links, Phase 10).
- Not yet done: record-level permissions (4.Q6, deferred; `docs/FUTURE_RELEASES.md`). The audit log (Phase 4B) is built.

### Tenant settings (roadmap Phase 2 — implemented)

Record: `docs/multi-tenancy/PHASE_02_SETTINGS_AND_BRANDING.md`.

- Business values live in `Tenant.settings`, a **`TenantSettings` object** (`src/models/tenant/tenant_settings.py`) stored on the tenant's `Tenants` row. It embeds one class per section: `StoreSettings` (with `StoreAddress`), `TaxSettings`, `DeliverySettings`, `EmailSettings`, `UrlSettings`, plus `order_number_prefix`. **Branding is not part of it:** it is its own record, `TenantBranding` (below). Read with `current_settings()` from `src/config/tenant_settings.py`: `current_settings().tax.rate`, `current_settings().email.send_order_update`. **Never read a business value from `config`** — `config.py` holds platform values only.
- `ApiAccessSettings` (`api_access`, 2.D17): `ecom_allow` / `ecom_deny`, lists of `EcomRoute` (`{method, rule}`), changing which routes this tenant's storefront key may call (see Authentication). `CacheSettings` (`cache`, 2.D18 / 2.D19): read-cache TTL per tenant — `default_ttl` (**default 60 s**), `items_ttl`, `categories_ttl`, `markets_ttl` (fall back to `default_ttl`), each seconds (0 = don't cache, max 86400) or `"container"` (kept until the Lambda container is recycled or the entry is evicted). **Anything over 60 s needs the tenant's recorded acceptance of `CacheSettings.CONSEQUENCES`** (`long_ttl_accepted_by` / `long_ttl_accepted_at`), recorded only by `scripts/tenant_settings.py set --accept-cache-risk "<who>"` at onboarding — never from a settings file — and needed again whenever the TTLs change to include one over 60 s. `validate()` rejects a long TTL without it, and `ttl_for()` falls back to 60 s if one is stored without it anyway. Applied by `BaseDAO._cache_ttl()` to the tenant's own tables only — the `Tenants` / `TenantApiKeys` caches always use the platform TTL, so a tenant can't delay its own suspension or key revocation. Long TTLs mean a change made in another container or by a script (prices, availability) can take that long to reach every request.
- Sections added for the shared admin console (`docs/ADMIN_CONSOLE_TENANT_SETTINGS_REQUEST.md`, decisions 2.7–2.11): `LocaleSettings` (`timezone` default `UTC`, `locales`, `currency` default `CAD`, `country`, `default_region`), `FeatureSettings` (per-tenant flags, **enforced by the backend** where the feature has an endpoint, 2.9), `PartialPaymentSettings`, `LinkSettings` (customer link lifetimes, capped by the platform `MAX_*_TTL_SECONDS`; the order-update email link uses `links.order_view_expiry_seconds`), `BoardSettings` / `PrepSheetSettings` / `MarketSettings` (console only), `PaymentSettings` (non-secret gateway settings; tokens never stored here). `email.orders_group` / `email.prep_group` and `branding.tagline` / `branding.login_hero_url` were added to existing sections. Branding colour defaults are Sweet Vanilla's palette (2.8). Internal notifications go to `settings.internal_orders_email()` (`email.orders_group`, else `store.email`).
- Each class declares its fields and defaults in `__init__`, has hand-written `to_dict()` / `from_dict()`, and lists each field's validation rule in `RULES` (field → converter from `src/core/model_helpers/settings_validators.py`, required); nested sections in `SECTIONS`. **Required** (2.1): `store.name`, `store.email`, `store.address.{street_name, city, postal_code, country, latitude, longitude}`, `tax.rate` — each is a property that raises `TenantSettingsError` (naming the field) when not set, never falls back. `TenantSettings.validate(raw_dict, require_complete)` checks a dict before it's stored; unknown keys are errors.
- Helpers in `src/config/tenant_settings.py`: `current_settings()`, `get_branding()` (dict for the templates), `delivery_pricing()` / `store_coordinates()` (floats for the delivery maths).
- **Edit** with `scripts/tenant_settings.py [--env-file .env.test] --tenant <id> show|set --file x.json [--accept-cache-risk "<who>"]|validate|verify-sender` (2.5). `set` deep-merges and validates before writing; changing `email.sender` resets `email.sender_verified`, which only `verify-sender` (checks SES) can set.
- **Email sender** (`resolve_sender()` in `src/services/email_service.py`, 2.2): the tenant's own `email.sender`, which must be verified (no shared fallback, see below). Display name = `store.name`, Reply-To = `store.email`. **Customer mail never uses the shared sender** ([spec](docs/CUSTOMER_MAIL_SENDER_RULE_REQUEST.md), owner rule, 2026-12-22): `email.sender` is a **required** setting, must be `sender_verified`, and a tenant without one fails the send (`SenderUnavailableError`, logged). **Only staff sign-in emails** (`send_email(staff=True)`: OTP, reset, set-password; counted against `limits.staff_emails_per_day`) use `SES_SHARED_SENDER`, so a tenant's broken or unverified sender cannot lock its staff out. **Enforced at creation:** `scripts/provision_tenant.py` (`require_verified_sender()`, `scripts/lib/ses_sender.py`) refuses a new tenant with no `email.sender` or one that isn't a verified SES identity, writes nothing, and stores `sender_verified: true` on success; see `docs/HOWTO/HOWTO_CREATE_TENANT.md` step 0. An own sender that isn't verified fails a customer send (logged `[email_sender_unavailable]`), never falls back. `EmailService.send_email()` never raises for this, so the triggering request is unaffected.
- **Branding record** ([spec](docs/ADMIN_CONSOLE_BRANDING_CUSTOMIZATION_REQUEST.md)): `TenantBranding` (`src/models/tenant/tenant_branding.py`, DAO `tenant_branding_dao.py`, table `TenantBranding`, one row per tenant with fixed key `branding_id = "current"`, listed in `DbSetup.tenant_tables()` so offboarding export and delete cover it) holds the six email fields, ten console fields (`accent_color`, `surface_color`, `ink_color`, `sidebar_color`, `sidebar_ink_color`, `logo_dark_url`, `favicon_url`, `welcome_image_url`, `font`, `preset`), `public_mode` and `customized_at`. **Only Nahoana operators write it, with `scripts/tenant_branding.py` (`show` / `set` / `clear`), through `BrandingLogic.apply()`**; there is no tenant or API-key write route (owner decision D4), and a later platform-key route belongs to the tenant management console. A write validates, then in one transaction saves the row, bumps the tenant's `config_version` (`TenantDAO.save_with`) and records a platform `tenant_settings_changed` audit event with old and new values. No record reads as the defaults (Sweet Vanilla's palette, `public_mode: "generic"`). `GET /api/tenants/current` returns `branding`, `public_mode` and `branding_customized` (true once an operator has written a branding value other than `public_mode`); `GET /api/tenants/public/<slug>` returns the branding only when `public_mode` is `full` (`branding: null` for `generic`, the default). Reads go through `BrandingLogic` with a strongly consistent read for the two answers (the console refetches the moment `config_version` moves) and an uncached read for emails. New tenant files may carry a `branding` object next to `settings` (`scripts/provision_tenant.py` writes it after the keys). The `BrandingFont` list (`system`, `inter`) is the console team's to extend. Image URL allow-listing is deferred to the platform route.
- **Branding in emails** (2.3): every template in `src/email_template/` reads `data.get("branding") or get_branding()` — name, contact email, phone, website, footer address, logo URL (from the branding record), `primary_color` / `light_color` / `background_color`. Values that reach HTML are validated free of `<`, `>`, `"`, and escaped again when rendered (2.D20). The customer order emails follow `locale.locales` (French and English only; both = bilingual, first one primary) via `src/email_template/language.py`, and every amount uses the tenant's currency (`src/utils/money.py`) (Phase 5).
- **Operating settings read** (`GET /api/tenants/current/settings`, `tenant_management.py`, contract V2-0.0.8; answers to the console team in `docs/DB_TEAM_QUESTIONS.md`): `{config_version, settings}`. VIEWER and above read `tax`, `delivery`, `partial_payment`, `inventory`, `links`, `board`, `prep_sheet`, `markets`, `payments`; an ADMIN session or the tenant admin key also reads `email`, `urls`, `api_access`, `cache`, `limits` (`SETTINGS_VIEWER` / `SETTINGS_ADMIN`). Never a secret. Gateway tokens live in SSM Parameter Store under the owner's per-environment prefix (names `<prefix>/<tenant_id>/<gateway>`; replaces the old `/nh/<env>/tenants/...`). The real prefixes and ARNs are **not in git**: they are in the gitignored `deploy/ssm-parameters.local.md`. KMS key still undecided (owner).
- **Reports for the console (V2-0.0.8):** `GET /api/stats/period-report?from=&to=` (`AnalyticsLogic.period_report`, MANAGER+, window at most 366 days): payments in the window (fees by `payment_source`, tax paid, by `payment_type`), delivery orders, plus two as-of-now snapshots (outstanding invoice balances with age buckets, committed revenue). `GET /api/audit/user-events` (ADMIN session, `AuditView.USER_EVENT_TYPES` only; the audit DAO filter accepts a list for `event_type`). Orders carry nullable `market_id` (validated by `OrderService.check_market`, list filter `?market_id=`); `GET /api/invoices/list?q=` also matches the order number.
- Tests: `tests/test_tenant_settings.py` (offline, moto). Typed models and the DAO guard: `tests/test_typed_models_and_dao.py`.

**Order capability token**: order/invoice/payment endpoints that resolve to a specific order and are reachable by the ecom key also require an `X-Order-Token` header, checked via `order_access_allowed()` in `src/core/security/access_control.py` against `Order.access_token_hash` (SHA-256; the plaintext token is never persisted). The admin key bypasses this check entirely. New order-scoped endpoints exposed to the ecom key must call `order_access_allowed(order, g.get("api_scope"), request)` themselves — it is not a decorator, there's no automatic enforcement. The plaintext token exists only in the `POST /api/orders/create` / `POST /api/preorders/create` response (`access_token` field, shown once) — it cannot be recovered later, so any later flow needing a working order link (e.g. a new email template, a resend action) must either be issued during that same creation request or go through the admin key.

**Soft deletes**: Items are marked `deleted=True` or `status="deleted"` — not hard-deleted from DynamoDB.

**Environment-aware DynamoDB**: Uses `DYNAMODB_HOST=http://localhost:8000` for local dev; omits the endpoint for AWS prod.

**User payloads**: user routes read only the fields their request schema declares (`src/handlers/tenant/user_management.py`: `UserCreate`, `UserProfile`, `UserBulkUpdate`; an unknown field is `400 VALIDATION_FAILED`). Never copy a request body onto a `User` with `setattr` or `from_dict`: that is how a role, a password hash or a user ID used to be settable through the wrong route. OTP and reset codes are stored hashed (`User.set_otp` / `set_reset_code`) and compared with `is_otp_valid` / `is_reset_code_valid`; never read `user.otp` or `user.reset_code` as the code.

**Boolean normalization**: Use `normalize_bool()` from `src/utils/utils.py` when handling boolean fields from request payloads (e.g., `is_taxable`). Without it, JSON `false` may be treated as truthy Python string `"false"`.

**Decimal serialization**: `quart_app.py` registers a `DecimalEncoder` on the app so all `Decimal` values are automatically serialized to strings in JSON responses. Model `to_dict()` methods should use `safe_decimal()` for numeric fields so DynamoDB receives `Decimal` objects (never raw floats).

**Pagination**: All `/list` endpoints support cursor-based pagination via `?limit=N&cursor=<str>`. Use `parse_pagination_params(request.args)` and `build_pagination(limit, cursor, next_cursor)` from `src/utils/utils.py` in every list handler. Page size limits come from `config["PAGINATION"]`.

### Configuration (`src/config/config.py`)

Platform config only, from environment variables. **Business values (store, tax, delivery pricing, email flags, order-number prefix, branding) are per-tenant settings** — see "Tenant settings" above; the old env vars for them (`NB_TAX_RATE`, `STORE_*`, `DELIVERY_*`, `TIP_TAXABLE`, `SES_SOURCE_EMAIL`, `SEND_ORDER_*`, `CUSTOM_PRODUCT_SUBJECT`, `ORDER_NUMBER_TENANT_PREFIX`) were removed in Phase 2.

| Variable | Default | Purpose |
|---|---|---|
| `DYNAMODB_HOST` | `http://localhost:8000` | DynamoDB endpoint for non-production runs. `config.py` reads `DYNAMODB_HOST`, falling back to the legacy lowercase `host`. |
| `ANALYTICS_CACHE_TTL_SECONDS` | `900` | Seconds a `GET /api/stats/...` result is kept per tenant in a warm container (`src/handlers/flow/analytics.py`); default 15 minutes because reports are not real-time (owner, 2026-12-22); `0` turns it off. A figure can be up to this old, and other containers keep their own copy. |
| `X_API_KEY_CONSOLE` | _(none)_ | The shared admin console's key. On its own reaches only the public auth routes; every other call also needs a staff `Authorization: Bearer` token (see "Staff authentication"). Unset means no console access. Never given to a storefront or tenant script. |
| `STAFF_*` (`STAFF_SESSION_MINUTES` 30, `STAFF_REFRESH_THRESHOLD_MINUTES` 10, `STAFF_ABSOLUTE_MAX_MINUTES` 240, `STAFF_CHALLENGE_MINUTES` 5, `STAFF_OTP_MAX_ATTEMPTS` 5, `STAFF_OTP_MAX_RESENDS` 3, `STAFF_LOGIN_MAX_FAILURES` 5, `STAFF_LOGIN_WINDOW_MINUTES` 15, `STAFF_LOGIN_LOCK_MINUTES` 15, `STAFF_IP_LIMIT` 50, `STAFF_IP_WINDOW_MINUTES` 15, `STAFF_RESET_LIMIT` 5, `STAFF_RESET_CODE_MINUTES` 30, `STAFF_RESET_CODE_MAX_FAILURES` 5, `STAFF_FORGOT_MIN_SECONDS` 1.0, `AUDIT_RETENTION_DAYS` 400, `AUDIT_MAX_WINDOW_DAYS` 30, `AUDIT_EXPORT_MAX_ROWS` 50000, `STAFF_PASSWORD_MIN_LENGTH` 12, `STAFF_PASSWORD_MAX_LENGTH` 128, `STAFF_SET_PASSWORD_LINK_MINUTES` 1440) | as listed | Staff session, lockout, rate-limit and password-rule numbers, grouped in `config["STAFF_AUTH"]`. |
| `X_API_KEY_PLATFORM` | _(none)_ | Platform key — reaches only `/api/platform/*` (e.g. `POST /api/platform/setup-db`), and every call must also send `X-Platform-Operator: <name>`. Unset means no platform access. Tenant keys are not env vars: they live hashed in `TenantApiKeys`. |
| `ECOM_ALLOWED_ROUTES` | Built-in `_DEFAULT_ECOM_ALLOWED_ROUTES` list in `config.py` | JSON array of `[method, route_rule]` pairs defining the routes the ecom key may call. Falls back to the built-in default (fail-safe, not fail-open) if unset or unparseable. Lets an ecom route be added/removed via `./build_lambda.sh --build false --env_action push` (or `diff`) — no code deploy needed. Route rule strings must match the exact Quart/Werkzeug rule (blueprint `url_prefix` + route path). Whole-list replace, not incremental. Background: `docs/ECOM_ALLOWED_ROUTES_ENV_CONFIG.md`. This is the **platform default** for every tenant; each tenant adds/removes routes in `settings.api_access` (2.D17). Never-allowed routes are dropped from it too. |
| `AWS_REGION` | `ca-central-1` | AWS region |
| `SES_SHARED_SENDER` | `""` | Shared platform sender (verified SES identity), used **only for staff sign-in mail** (OTP, password reset); never for customer mail (owner rule, 2026-12-22). Unset means staff sign-in emails fail (logged). Never Sweet Vanilla's sender. |
| `GEOCODING_USER_AGENT` | `nahoana-tenant-db/1.0` | Nominatim User-Agent, one platform value for every tenant (2.4) |
| `SHOP_CANONICAL_ORIGIN` | `http://localhost:3000` | Shared storefront origin for order-view links, used when a tenant has no `urls.shop` setting |
| `ADMIN_URL` | `http://localhost:4000/` | Base URL for the admin frontend — used to build set-password and reset links sent by email (`<ADMIN_URL>/t/<slug>/auth/reset-password?username=...&reset_code=...`) |
| `MAX_PAGE_SIZE` | `100` | Maximum items per paginated response |
| `CACHE_TTL_SECONDS` | `60` | Read-cache entry lifetime (per Lambda container). Upper bound for a change made elsewhere (other container, scripts) to reach every request. |
| `CACHE_MAX_ENTRIES` | `5000` | Read-cache size cap per container, least-recently-used eviction |
| `CACHE_MAX_ENTRIES_PER_OWNER` | `1000` | Read-cache cap per tenant (and for the platform tables), so one tenant can't evict the others |
| `CACHE_VERSION_STAMP` | `false` | When true, every write to a cached tenant table also bumps `Tenant.data_versions[table]` so other containers drop their cached copies at their next cached read (one extra write per write; one per bulk request) |
| `BULK_MAX_ENTRIES` | `200` | Most entries one bulk request (`bulk-create/update/upsert/delete`) may carry; more is `400` |
| `DEFAULT_PAGE_SIZE` | `20` | Default items per paginated response |
| `SNS_TOPIC_ARN` | — | Email notifications via SNS |
| `TABLE_PREFIX` | `""` | **Environment** prefix: `TABLE_PREFIX` + base name (`BaseModel.get_table_name()`), e.g. `nh_Orders`, shared by every tenant (records keyed by `tenant_id`, 3.8). **Owner rule: `nh_` on the prod Lambda, `nh_test_` on the test Lambda** — in production the app refuses to start with anything else (`_check_table_prefix()`, `src/config/config.py`), so Sweet Vanilla's unprefixed tables in the shared AWS account are unreachable. Tenant ids are validated by `validate_tenant_id()` (`src/utils/tenant_ids.py`): lowercase letters, digits, `_`, `-`, starting with a letter, 1–31 characters, `platform` reserved. Doesn't affect generated IDs. Empty is fine for local development. |
| `PAY_LINK_TOKEN_SECRET` | _(none — required)_ | Signs/verifies `X-Pay-Link-Token`. **No default value** — unlike `X_API_KEY_PLATFORM`, a source-baked fallback here would let anyone with repo access mint valid payment-authorizing tokens. All three `/api/pay-link/...` handlers return `500` if this is unset, checked per-request (no app-startup validation hook exists in this codebase). Never shared with any consumer. |
| `MAX_PAY_LINK_TTL_SECONDS` | `2592000` (30 days) | Maximum lifetime of a minted pay-link token, enforced by the mint endpoint's `exp` sanity check |
| `ORDER_LINK_TOKEN_SECRET` | _(none — required)_ | Signs/verifies the derived, read-only order-view link token (a second form of `X-Order-Token`). **No default value**, same fail-closed reasoning as `PAY_LINK_TOKEN_SECRET`. `GET /api/orders/<order_id>/link-token` returns `500` if unset. Never shared with any consumer. |
| `MAX_ORDER_LINK_TTL_SECONDS` | `604800` (7 days) | Maximum lifetime of a minted order-view link token, enforced by the mint endpoint's `exp` sanity check |

The store address (tenant setting `store.address`, required, with coordinates) is the origin for delivery distance calculations (`src/services/address_calc.py`).

### Blueprint URL Prefixes

| Blueprint | Prefix |
|---|---|
| client_management | `/api/clients` |
| order_management | `/api/orders` |
| item_management | `/api/items` |
| category_management | `/api/categories` |
| discount_management | `/api/discounts` |
| payment_management | `/api/payments` |
| invoices_management | `/api/invoices` |
| preorder_management | `/api/preorders` |
| user_management | `/api/users` |
| delivery_management | `/api/delivery` |
| order_tracking | `/api/tracking` |
| analytics | `/api/stats` |
| market_management | `/api/markets` |
| notification_management | `/api/notifications` |
| pay_link_management | `/api/pay-link` |
| tenant_management | `/api/tenants` |

### Order Flow

Orders go through status transitions defined in `src/models/constants.py` (`OrderStatus` enum). Pricing is assembled in `order_logic.py`: item subtotal → delivery cost (distance-based via geocoding) → tax (by destination, see Order Summary) → final total. Invoice generation is triggered separately via `invoice_logic.py`.

**Terminal statuses**: `Delivered` and `Completed` are both terminal, flow-specific, and never both applicable to the same order. `Delivered` is reached only from `In Transit` (delivery flow). `Completed` is reached only from `Ready for pick-up` (pickup flow) — it does not alias `Delivered`. Both block further item updates and order cancellation, and both are included in the refund-eligible order-status set on `DELETE /payments/refund/<id>` and `POST /payments/refund/manual/<id>` (alongside `Deposit Received`, `Payment Received`). See [spec](docs/archive/FIX_COMPLETED_STATUS_DOCS_GAP.md) for why this note was added after the fact.

### Order Access Control (ecom key scoping + order capability token)

Added because `order_id`/`client_id`/etc. were only 6 hex chars (~16.7M possible values) — guessable, not secret. (Since Phase 3, P1, new IDs have 12 hex chars — `<table>_<12 hex>`, e.g. `orders_3f9a1c07b2de`, `generate_object_id()` — far harder to guess, but still not a credential.) and previously any caller holding the single shared API key could act on any order purely by knowing its ID.

**Two key scopes per tenant**, resolved in `check_api_key()` (`quart_app.py`) into `g.api_scope`:
- `admin` → unrestricted within its tenant, used by the admin console and scripts.
- `ecom` → used by the storefront, restricted to `ECOM_ALLOWED_ROUTES` (a `{(method, route_rule), ...}` set resolved by `src/config/config.py`, defaulting to a built-in list and overridable via the `ECOM_ALLOWED_ROUTES` env var — see Configuration table). Anything not on that list is `403` before it ever reaches a handler. **Default-deny** — adding a new storefront-facing route requires adding it to that set explicitly, either by editing the built-in default in `config.py` or by pushing an updated `ECOM_ALLOWED_ROUTES` env var (no code deploy needed for the latter). Per tenant, `settings.api_access` adds/removes routes on top of that default (2.D17); never-allowed routes stay closed.

**Order capability token** (`src/core/security/access_control.py`): a 192-bit secret (`secrets.token_urlsafe(24)`), generated once per order at creation time, stored only as a SHA-256 hash (`Order.access_token_hash`) — the plaintext is never persisted anywhere. `POST /api/orders/create` and `POST /api/preorders/create` return the plaintext once, as `access_token` in the response body. Every order/invoice/payment endpoint reachable by the ecom key that resolves to a specific order calls `order_access_allowed(order, g.get("api_scope"), request)` and expects it as the `X-Order-Token` header — `403` if missing or mismatched. Admin scope always passes. Orders created before this existed have `access_token_hash = None`, which always fails the ecom-scope check — those orders are reachable via the admin key only.

This is **not** a decorator or global hook — each handler calls `order_access_allowed()` explicitly after loading the order (or resolving it via `invoice.order_id` / `payment.order_id`). A new order-scoped endpoint must add this call itself; there's nothing that enforces it automatically.

Because the plaintext token only exists in memory for the duration of the creation request, no other code path can ever recover it later — not a "resend confirmation" action, not a new email template added after the fact. `send_order_confirmation()` (`notification_management.py`) is the only place besides the create handlers themselves that has it in scope, because it's invoked in the same request. Anything needing a working customer-facing order link outside that window uses the admin-key-mediated derived order-view link token instead (see "Derived order-view link token" below) — this gap is closed, not open.

Storefront side (capturing and forwarding the token): `nahoana-core-front`'s CLAUDE.md, "order capability token".

**Derived order-view link token (scoped second form of `X-Order-Token`).**
Added so the admin console's plain "Send by Email" invoice action can link
to the storefront's order-view page for orders that never had a real
`access_token` minted (admin-created Draft orders, or any order whose
plaintext token was never captured by the caller). Design/implementation
plan: `docs/ORDER_VIEW_LINK_TOKEN_REQUEST.md`,
`docs/archive/ORDER_VIEW_LINK_TOKEN_DB_LAMBDA_IMPLEMENTATION_PLAN.md`,
`docs/ORDER_SELF_SERVICE_TIERS_REQUEST.md` (adds the `scope` claim below),
`docs/archive/ORDER_SELF_SERVICE_EDIT_DB_LAMBDA_IMPLEMENTATION_PLAN.md` (adds `full`
scope and the two endpoints it unlocks).

- `GET /api/orders/<order_id>/link-token?exp=<unix_ts>&scope=<read|pay|full>`
  — admin key only (absent from `ECOM_ALLOWED_ROUTES` on purpose, same
  pattern as the pay-link mint endpoint). Mints a self-describing
  `<exp>.<scope>.<hmac_hex>` token, HMAC-SHA256-signed over
  `f"{order_id}:{scope}:{exp}"` with `ORDER_LINK_TOKEN_SECRET`
  (`mint_order_link_token()` in `src/core/security/access_control.py`). `exp` must be
  in the future and within `MAX_ORDER_LINK_TTL_SECONDS`. `scope` defaults to
  `"read"` if omitted (fail-closed — an un-updated caller gets the narrower
  capability); any value outside `ORDER_LINK_SCOPE_HIERARCHY` is rejected
  with `400` rather than silently downgraded. Overwrites
  `Order.active_order_link_exp` — supersedes any prior token for that order,
  **regardless of its scope**.
- **Hierarchy**: `full` implies `pay` implies `read` — a higher scope
  satisfies any lower requirement, never the reverse. Defined by
  `ORDER_LINK_SCOPE_HIERARCHY = ("read", "pay", "full")` in
  `access_control.py` (ascending; rank comparison via `.index()`, same
  pattern the admin console's `config/roles.js` `ROLE_HIERARCHY` already
  uses). **One exception to "higher always works":** `PUT
  .../items` requires `full` specifically — a `pay`-scope token does not
  satisfy it, even though `full` satisfies everything `pay` does. `PUT
  .../tip` requires only `pay` (satisfied by `pay` or `full`).
- `order_access_allowed(order, scope, request, required_scope=None)`
  returns one of `None` (denied), `"admin"`, `"real"` (matched
  `access_token_hash`), or `"derived"` (matched a valid, scope-satisfying
  derived token) — every non-`None` value is truthy, so existing
  `if not order_access_allowed(...)` call sites are unaffected; only a call
  site that needs to know *which* credential matched inspects the string.
  `required_scope` **defaults to `None`** (fail-closed) so a write endpoint
  that forgets to touch its call site never gains derived-token acceptance
  by accident. The four read endpoints pass `required_scope="read"`: `GET
  /orders/full/<id>`, `GET /orders/id/<id>`, `GET /invoices/id/<id>` (via the
  invoice's resolved order), `GET /payments/order/<id>` (via the order).
  `PUT /orders/update/<id>` (the *general* update endpoint — distinct from
  `PUT .../items` below), `POST /invoices/create`, and
  `POST /notifications/order-confirmation` still call it with no argument —
  the derived form never unlocks them, at any scope.
- **`PUT /orders/update/<order_id>/items` (`full` scope) — item add/remove/
  quantity/product changes, pickup↔delivery switching, and promo-code
  entry** (`discount_ids`). Explicit field allowlist — any other top-level
  key is rejected with `400`. Admin key OR a `full`-scope derived token; the
  admin key path is the admin console's existing `Order.EDIT_ORDER_ITEM`
  call site (pre-existing route, not new — new is the derived-token auth
  path and the delivery/discount fields). Gated on `order.status ==
  "Draft"` (`409` otherwise) — the same guard that already implies zero
  completed payments in this codebase. The `tip` sentinel is rejected here
  outright (`400`), even for the admin key — tip has exactly one entry
  point, the endpoint below. Since the caller can therefore never resend an
  existing tip line through this endpoint, `orderItems`'s full-replace
  semantics carry any existing tip line(s) forward automatically across the
  edit — an item/delivery edit no longer silently wipes a tip set moments
  earlier via `PUT .../tip`. The
  discount **sentinel** (see "Price trust" below) is rejected here for any
  non-admin caller.
- **`PUT /orders/update/<order_id>/tip` (`pay` scope, satisfied by `full`
  too) — sets or clears the tip line.** `{"tip_amount": <non-negative
  number>}` only, no `orderItems` array — deliberately narrow so a
  `pay`-scope caller can never smuggle a real item change in under cover of
  a tip update. `tip_amount: 0` removes the tip line
  (`OrderLogic.set_tip()`). Same `order.status == "Draft"` gate, `409` if
  not.
- **Both new endpoints resync the linked invoice** (`_resync_invoice_if_exists()`
  in `order_management.py`) after saving the order — only if an invoice
  already exists for that order (no invoice yet → nothing to sync, mirrors
  the admin console's own `OrderController.edit` behavior). Response
  includes recomputed `order_total` (`summary["total_after_charge"]`) and
  `balance_due` so the caller doesn't need a second round-trip.
- **Price trust — real catalogue item prices are always server-derived,
  unconditionally**, for every caller including the admin key (tightened
  from the previous "only when customized" behavior — confirmed no admin console
  workflow depends on submitting an arbitrary plain-item
  price; every line price it sends is already computed client-side from the
  catalogue). `_build_validated_order_item()` in `order_management.py` now
  raises if an `item_id`/`option_id` doesn't resolve against the item
  master, rather than falling back to trusting the payload.
- **`OrderLogic.DISCOUNT_SENTINEL = "discount"`** — an admin-console-only
  line item (same architectural pattern as `TIP_SENTINEL`) for an ad-hoc
  price reduction the discount-code engine doesn't model. Bypasses the
  catalogue lookup; price/amount is caller-supplied by design (typically
  negative — summed directly into `pre_discount_total`, no sign-flip logic
  needed elsewhere) and therefore can never be made safe for a lower-trust
  caller the way a real item's price now is. `_build_validated_order_item()`
  takes `allow_discount_sentinel` (default `False`, fail-closed); every call
  site passes `g.get("api_scope") == "admin"` — checking the caller's own
  API key scope, not just whether the order-level auth check passed, since
  a *real* `access_token` holder is the customer themselves, not staff.
  Always non-taxable. Never accepted from any derived token, at any scope.
- **`POST /payments/create` passes `required_scope="pay"`** — the one write
  endpoint a derived token can reach, and only when its embedded scope is
  `pay`. This alone is **not sufficient authorization to write a payment**:
  when `order_access_allowed(...)` returns `"derived"` (not `"real"`, not
  `"admin"`), the handler additionally requires `payment_source` to be
  `Helcim` or `Square` and silently forces `payment_method = "Online"` —
  the same restriction `POST /api/pay-link/<invoice_id>/payments` already
  applies to its own mailed credential (`X-Pay-Link-Token`), reused here
  because a `pay`-scope order-view link carries the same "mailed,
  forwardable" trust tier. Without this, a leaked link could `POST` a
  fabricated `{"payment_source": "Cash", "status": "Completed"}` and mark
  an order paid with no money having moved through a gateway. See
  `docs/ORDER_SELF_SERVICE_TIERS_REQUEST.md`'s "Payment-source restriction
  on `POST /payments/create`" for the full rationale, including why this is
  a handler-level guard (`PaymentLogic.create_payment` itself stays
  unaware of which credential authenticated the request) rather than a
  redirect through the pay-link namespace.
- **Single-live, multi-use**: like `Invoice.active_pay_link_exp`, only the
  most recently minted `active_order_link_exp` is ever valid — re-minting
  (e.g. staff re-sends the invoice, at any scope) immediately retires the
  previous token even though its own `exp` hasn't passed. Unlike the
  pay-link flow there is no consumption ledger — the live token can be used
  repeatedly (page revisits), not burned on first use.
- **Revoked on cancellation**: `_revoke_pay_link_if_canceled()` in
  `order_management.py` (despite its pay-link-specific name, historical)
  also nulls `Order.active_order_link_exp` the instant an order transitions
  to `Canceled`, at the same three call sites that already revoke the
  pay-link (`DELETE /orders/cancel/<id>`, `PATCH /orders/status/<id>`,
  `PATCH /orders/<id>/override-status`) — an issued link must not outlive
  the order it points to, regardless of its scope.
- `ORDER_LINK_TOKEN_SECRET` (no default, fails `500` if unset) and
  `MAX_ORDER_LINK_TTL_SECONDS` (default 7 days) — see Configuration table.

### Read paths: indexes before scans (2026-12-22, branch `perf/dynamodb-reads`)

A tenant table's "scan" is a Query on the tenant's whole partition: still every record billed and deserialized. Prefer an index. `BaseDAO.lookup_by_index(index, attr, value)` and `lookup_by_index_range(index, low, high)` Query it and, if the index is not on the live table yet (`ValidationException`), log `[missing_index]` and fall back to the filtered read, so code can be deployed before `scripts/add_gsi.py` runs (needed only for tables created before the index was declared: `--model Order --index CreatedAtIndex`, `--model Invoice --index ClientIdIndex`; done on `nh_test_` 2026-12-22, prod has no tables yet so `setup-db` creates them with the indexes). The orders list (`OrderHandler._candidates`) reads the narrowest slice: `?client_id` (`ClientIdIndex`), delivery-date range (`DeliveryDateIndex`), `?from`/`?to` (`CreatedAtIndex`), `?status` (`StatusIndex`), else the whole list; every filter is applied again to the slice. Also: order pricing loads discounts with `DiscountDAO.batch_get` (primary key), the category-by-name fallback uses `NameIndex`, client merge counts/moves invoices through `Invoice.ClientIdIndex`, stale-draft release reads `Orders.StatusIndex`, `low_stock` reads the cached item list. Not done: client email/phone index (email is matched case-insensitively and stored as typed), analytics rollups, `ProjectionExpression`.

### Order & Invoice Numbers

`Order.order_number` and `Invoice.invoice_number` (distinct from `order_id`/`invoice_id`, the
DynamoDB primary keys) use a shared human-readable, collision-checked format:
`{TENANT_PREFIX}-{YYMMDD}-{RANDOM}`, e.g. `SV-260827-48213`. Design rationale:
`docs/archive/ORDER_NUMBER_HUMAN_READABLE_REQUEST.md` / `docs/archive/INVOICE_NUMBER_HUMAN_READABLE_REQUEST.md`.

- `TENANT_PREFIX` — tenant setting `order_number_prefix` (default `NH`), shared by both
  order and invoice numbers.
- `YYMMDD` — creation date, narrowing the collision domain to one tenant-day rather than leaving
  it unbounded.
- `RANDOM` — 5 zero-padded digits from `secrets.randbelow()` (`generate_human_number()` in
  `src/utils/utils.py`). Not a counter — genuinely random per candidate.
- **Uniqueness is enforced by `BaseModel.generate_unique_number(index_name, key_name)`**
  (`src/core/base_model.py`), which generates a candidate and checks it against the model's
  existing GSI (`OrderNumberIndex` / `InvoiceNumberIndex`) before accepting it, retrying up to 5
  times. Exhausting all attempts raises `RuntimeError` — treated as a bug to investigate (e.g. the
  GSI query failing), not a routine outcome, given the ~100,000-value daily namespace. Called from
  `Order.__init__` / `Invoice.__init__` in place of the old `generate_number()` call whenever
  `order_number`/`invoice_number` isn't explicitly passed in.
- **Invoices really get it now** (Phase 3 record 3.D9): `InvoiceLogic.generate_invoice_data()`
  used to pass `invoice_number = "INV-<unix seconds>"` (inherited), so every created invoice
  bypassed this generator — no tenant prefix, and two invoices in the same second collided. It now
  passes `None`; `GET /api/invoices/generate/<order_id>` (preview) returns `invoice_number: null`.
  Existing `INV-…` numbers stay as they are.
- **Not backfilled** — existing orders/invoices keep their old 16-digit
  `YYMMDDHHMMSS`+random-4-digit numbers (`generate_number()`, still used nowhere else but kept in
  `BaseModel` in case other callers are added). Only new records get the new format; lookups by
  `order_number`/`invoice_number` are exact-match against the GSI regardless of format, so no
  dual-read logic is needed.
- **`Order.from_dict()` must pass `order_number=data.get("order_number")` into the constructor** —
  omitting it (as it did until `docs/archive/FIX_ORDER_NUMBER_REGENERATED_ON_LOAD.md`) makes `__init__`'s
  `order_number or self.generate_unique_number(...)` fallback regenerate a brand-new random number
  on every single rehydrate from DynamoDB, including inside update handlers that `.save()` the
  object afterward — silently overwriting the real stored value on every write. `Invoice.from_dict()`
  already did this correctly; mirror that pattern for any future model using this same
  generate-once-on-create convention.
- **`OrderDAO.save()` backfills a missing/empty `order_number` immediately before every write** —
  a defensive backstop (not the primary fix above) so any order that still reaches `save()` without
  one gets healed on its next update instead of being persisted without a number again.

### Order Summary

`OrderLogic.calculate_order_summary(order)` in `src/business_logic/sales/order_logic.py` returns the full breakdown used in all order responses:

- `pre_discount_total` — sum of all line subtotals before discounts (includes tip)
- `discounted_subtotal` — sum after best-match discount per line
- `discount_total` — amount saved
- `taxable_subtotal` / `non_taxable_subtotal` — split by `is_taxable` flag per line
- `tax` — applied only to taxable lines; the sum of `taxes[].amount`
- `taxes` — `[{name, rate, amount}]`, one entry per tax charged (Phase 5). Which taxes apply depends on the delivery destination: pickup and the store's own region use `tax.components` (or one tax `tax.name` at `tax.rate`); another province or state of the store's country uses `tax.regions` (once any is listed, an unlisted region is refused, `TaxRegionError` 422); another country is untaxed and only allowed with `tax.ships_internationally` + `tax.international_no_tax_confirmed`. Per line and per component, each rounded to the cent. Resolved by `OrderLogic.tax_components(order)` / `TenantSettings.tax_for_destination()`. Invoices carry `taxes[]` (and `currency`, frozen at creation) the same way (`InvoiceTax`)
- `currency` — the tenant's `locale.currency` (default CAD)
- `total_before_charge` — discounted subtotal + tax
- `charge_amount` / `charge_type` — aggregated from payments (e.g. credit card surcharge)
- `total_after_charge` — final amount owed
- `tip_amount` — sum of tip line(s) (`item_id == "tip"`)
- `tip_tax` — tax on tip (tenant setting `tax.tip_taxable`, default `false`)
- `total_before_tip` — `pre_discount_total − tip_amount` (order subtotal excluding tip)
- `payment_total` — sum of approved/paid/completed payments
- `balance_due` — total_after_charge − payment_total

The delivery line item is included in `items` when `delivery_method == "Delivery"` and is built by `OrderLogic.build_delivery_line()`. It is non-taxable by default (tenant setting `tax.delivery_taxable`, default `false`).

**Tip sentinel** (`item_id = "tip"`): send `{ "item_id": "tip", "quantity": 1, "price": <amount>, "option_id": "<label>" }` in `orderItems`. The sentinel bypasses the item catalogue entirely — no DynamoDB lookup. `option_id` and `option_name` both carry whatever string is stored (e.g. `"10%"`). Taxability is controlled by the tenant setting `tax.tip_taxable`. Tip lines are never discounted. Defined by `OrderLogic.TIP_SENTINEL = "tip"` in `order_logic.py`.

**Discount IDs on orders**: `discount_ids` (array, max one entry) is accepted on `POST /api/orders/create`, `PUT /api/orders/update/:id`, and `POST /api/preorders/create`. Backend validates the discount exists and `is_active` (status = `"active"` and within date range) — returns `422` on violation. On `PUT /update`, the key is optional: present+non-empty replaces the current discount, present+empty clears it, absent leaves it unchanged.

**Discount engine** (`OrderLogic.apply_line_discount` in `order_logic.py`): called per catalogue line during `itemized_lines()`. Tip and delivery lines are never discounted.

| `scope` | Applies to | How amount is computed |
|---|---|---|
| `"order"` | Every catalogue line (prorated) | `order_reduction × (line_subtotal / catalogue_subtotal)` |
| `"item"` | Lines where `item_id` matches `discount.item_id` | Percent or fixed off the line subtotal |
| `"category"` | Lines where `category_id` matches | Percent or fixed off the line subtotal |
| `"associated_items"` | Lines whose `item_id` is in `associated_item_ids` | Percent or fixed off the line subtotal |

The discount value field is `discount_value` (not `percent`). `type = "percent"` means `discount_value` is a percentage (e.g. `15` = 15%); `type = "fixed"` means it is a flat dollar amount. Best-match (largest reduction) wins per line. Scope mismatch is a silent no-op — ID stored, no line discounted.

Discount lookup by code: `GET /api/discounts/lookup?code=<str>` uses the `CodeIndex` GSI. Code matching is case-sensitive (exact match against stored value). Returns `404` if unknown, `410` if inactive/expired.

### Pagination

All `/list` endpoints support cursor-based pagination via DynamoDB's `LastEvaluatedKey` mechanism. Cursors are opaque base64-encoded strings — callers pass them back verbatim.

**Query params:** `?limit=N&cursor=<str>` (both optional; defaults from `config["PAGINATION"]`)

**Response envelope** (added to all paginated responses):
```json
{
  "pagination": {
    "limit": 20,
    "cursor": null,
    "next_cursor": "eyJvcm...",
    "has_more": true
  }
}
```
`next_cursor: null` means no more pages. Callers that don't send `limit`/`cursor` get the first page with default size — fully backward compatible.

**Implementation pattern for new list endpoints:**
```python
from src.utils.utils import parse_pagination_params, build_pagination

limit, cursor = parse_pagination_params(request.args)
items, next_cursor = SomeDAO.list_page(limit=limit, cursor=cursor)
return await success_response(
    "...", [item.to_dict() for item in items],
    pagination=build_pagination(limit, cursor, next_cursor),
)
```

**Search / filter pattern** — when a list endpoint needs `?q`, `?status`, or similar Python-side filters, use the full-scan + offset-cursor path:
```python
import base64 as _b64, json as _json

q = (request.args.get("q") or "").strip().lower()
status_filter = (request.args.get("status") or "").strip()

if not q and not status_filter:
    # fast path — DynamoDB-paginated scan
    items, next_cursor = SomeDAO.list_page(limit=limit, cursor=cursor)
else:
    # filtered path — full scan + Python filter + offset cursor
    all_items = SomeDAO.scan()
    if status_filter:
        all_items = [i for i in all_items if (getattr(i, "status", "") or "") == status_filter]
    if q:
        all_items = [i for i in all_items if q in (getattr(i, "name", "") or "").lower()]
    start = 0
    if cursor:
        try: start = int(_json.loads(_b64.b64decode(cursor).decode()).get("offset", 0))
        except Exception: start = 0
    page = all_items[start : start + limit]
    next_cursor = _b64.b64encode(_json.dumps({"offset": start + limit}).encode()).decode() \
        if start + limit < len(all_items) else None
```

**Endpoints with search/filter support** (as of v3.5):

| Endpoint | `?q` searches | Extra filters |
|---|---|---|
| `GET /api/items/list` | `name`, `sku` | `?status` |
| `GET /api/orders/list` | `order_id`, `order_number`, client full name ([spec](docs/archive/FIX_ORDERS_LIST_ORDER_NUMBER_SEARCH.md)) | `?status`, `?from`, `?to`, `?source`, `?delivery_date_from`, `?delivery_date_to`, `?sort`, `?order` (delivery-date range filter + sort — [spec](docs/archive/FIX_ORDERS_LIST_DELIVERY_DATE_FILTER_SORT.md), (docs/archive/FIX_ORDERS_LIST_DELIVERY_METHOD_FILTER.md) |
| `GET /api/categories/list` | `name`, `description` | `?status` |
| `GET /api/discounts/list` | `code`, `name` | `?status`, `?type` |
| `GET /api/users/list` | `username`, `email`, `firstname`, `lastname` | `?status`, `?role` |
| `GET /api/markets/list` | `name` | `?status` |

**DAO methods:**
- `BaseDAO.list_page(limit, cursor, filter_attr=None, filter_value=None, exclude_filter=False)` — paginated full-table scan with optional single-attribute filter. When `exclude_filter=True` the FilterExpression uses `ne()` instead of `eq()` (e.g. exclude merged clients).
- `BaseDAO.list_page_by_gsi(index_name, key_name, key_value, limit, cursor)` — paginated GSI query

> **Note:** DynamoDB `Scan` with `Limit` applies the limit *before* filter expressions — a page may return fewer items than `limit` even when `has_more=True`. GSI queries (`list_page_by_gsi`) don't have this issue. The Python-filter path (used when `?q` or `?status` are present) scans all items first so offset cursors are stable within a result set.

### Geocoding

All geocoding uses the free Nominatim (OpenStreetMap) API via `src/services/address_calc.py`. The shared entry point for all order/preorder address resolution is `resolve_delivery_address()` in `src/services/geocoding.py`.

**Async geocoding**: `geocode_address()` is `async` and fetches Nominatim with the stdlib (`urllib.request` via `asyncio.to_thread` in `_fetch_json`; no HTTP client dependency). Every function in the call chain that reaches it must also be `async` and `await` it — this includes `resolve_delivery_address`, `OrderLogic.calculate_order_summary`, `OrderLogic.itemized_lines`, `OrderLogic.build_delivery_line`, `OrderLogic.create_delivery_line_item`, `OrderLogic.is_delivery_address_in_area`, `OrderLogic._calculate_delivery_price`, `OrderLogic.generate_payment_summary`, `OrderLogic.preview_order_summary`, `OrderLogic.recalculate_totals`, `InvoiceLogic.generate_invoice_data`, `_enrich_invoice_items_with_customizations`, `send_order_confirmation`, and `_geocode_location`. Do not add new sync callers anywhere in this chain.

**Decision tree** (applied on order create, order update, and preorder create):

| Scenario | Behaviour |
|---|---|
| Pickup order | No geocoding. Address stored as-is. |
| Delivery + payload has lat/lng | Use payload coords. `geocode_source = "payload"`. |
| Delivery + no payload coords + address changed or coords missing | Call Nominatim. `geocode_source = "nominatim"`. |
| Delivery + no payload coords + address unchanged | Copy existing coords forward. No API call. |
| Geocoding fails (any reason) | Address stored without coords. Delivery charge falls back to the tenant's `delivery.default_price`. |
| Address outside delivery area (coords available) | `ValueError` raised, delivery line blocked. |

**`geocode_source` field** on `Address` model tracks the origin of coordinates: `"nominatim"`, `"payload"`, or `""` (failed/not attempted). Persisted to DynamoDB.

**Market geocoding** (`src/handlers/crud/market_management.py`):
- On create: location is geocoded once via `_geocode_location()`.
- On update: `_address_changed()` diffs civic_number, street_name, town, postal_code, province, country. Re-geocodes only if address fields changed; otherwise carries existing coords forward.
- Old orders keep the market coords from the time they were placed — market location changes do not cascade to existing orders.

**Client addresses**: never geocoded. Billing address is financial only.

**Known limitation**: No caching layer. Nominatim has a 1 req/sec rate limit. Repeat addresses hit the API every time. A caching layer (in-memory or DynamoDB-backed) is the next planned improvement.

### Preorder Flow

`POST /api/preorders/create` creates a client and an order atomically in a single call. The handler in `src/handlers/flow/preorder_management.py` fetches item master records via `ItemDAO.batch_get()` before building `OrderItem` objects so that `is_taxable` is correctly inherited from the item master — not trusted from the payload.

If `client.client_id` is present in the request body, the existing client is reused **only if the ecom-scoped request's `email` or `phone_number` matches the stored client record** (`client_identity_matches()` in `src/core/security/access_control.py`) — otherwise a new client record is created instead, silently, same as if `client_id` had not been sent (any resulting duplicate is reconciled later via the Client Merge Flow). This guards against a guessable `client_id` (6 hex chars) being used to attach a new order to a client the caller has no relationship to. Admin-scoped requests bypass the check and reuse `client_id` unconditionally. Returns `404` if the client does not exist. All other `client` fields are ignored when an existing `client_id` is reused as-is (i.e. on a match or admin bypass).

### Bulk Create/Update Pattern

The following domains support bulk operations via dedicated endpoints:

| Domain | Bulk Create | Bulk Update |
|---|---|---|
| Items | `POST /api/items/bulk-create` | `PUT /api/items/bulk-update` |
| Categories | `POST /api/categories/bulk-create` | `PUT /api/categories/bulk-update` |
| Discounts | `POST /api/discounts/bulk-create` | `PUT /api/discounts/bulk-update` |
| Users | `POST /api/users/bulk-create` | `PUT /api/users/bulk-update` |
| Markets | `POST /api/markets/create` (existing) | — |

All bulk endpoints accept either a single object `{}` or an array `[{}, {}]` in the request body. Handlers normalize both forms to a list before processing.

**Partial success**: update endpoints loop over all entries independently. Entries that fail (missing ID, record not found, validation error) are collected in an `errors[]` array alongside the `updated[]` / `created[]` results — the rest still succeed. The HTTP status is always `200`/`201` as long as the request itself parsed correctly; callers must inspect `errors[]` to detect per-entry failures.

### DB Setup (`POST /api/platform/setup-db`)

`POST /api/platform/setup-db` — **platform key only**; creates every missing table of the environment: the platform tables (`Tenants`, `TenantApiKeys`, `TenantSlugs`, `StaffSessions`, `AuthAttempts`, `PlatformAuditEvents`; those with a `ttl` get DynamoDB TTL) and the shared tenant tables. No payload, no tenant context. Run once per environment; adding a tenant creates no table. `POST /api/setup-db` (tenant admin key) and `SETUP_COMPLETED` were removed (3.D5): a tenant key must not create or alter environment-wide tables.

All logic lives in **`src/business_logic/tenant/db_setup.py`** (`setup_all_tables()`, `setup_platform_tables()`, `tenant_tables()`, `_ensure_table()`). Table names come from `get_table_name()` (environment prefix + base name).

**Per-table logic (idempotent):**

| Condition | Outcome |
|---|---|
| Table does not exist | Created via `model_cls.create_table()` |
| Table exists, has ≥ 1 item | Skipped — `"table exists and has data"` |
| Table exists, is empty | Skipped — `"table exists (empty)"` |

Tables covered (in order): `Categories`, `Items`, `Discounts`, `Clients`, `Orders`, `Payments`, `Invoices`, `Markets`, `Users`, `Inquiries`, `ClientCreditEntry`, `PayLinkConsumption`, `PaymentClaims`, `UserClaims`, `AuditEvents`, `CustomizationGroups`; the platform tables also include `PlatformAuditEvents`. Sub-object classes (`ItemImage`, `ItemSize`, `ItemOption`, `Address`, the embedded `CustomizationGroup`, `CustomizationChoice`) are embedded in parent records — they have no standalone tables.

### Customization group library (phase 1 built 2026-12-16)

Groups can live on their own and be shared: `CustomizationGroup` (`src/models/catalog/customization_group.py`, table `CustomizationGroups`, DAO `CustomizationGroupDAO`), handler `src/handlers/crud/customization_group_management.py` at `/api/customization-groups` (list/get/create/update/soft delete, `GET /usage/<id>`, `POST /duplicate/<id>`; writes need the `customization` feature). Items and options point at library groups by id: `Item.customization_group_ids` (offered whatever the option) and `ItemOption.customization_group_ids` (only with that option), changed only through `PUT /api/items/<id>/customization-groups` and `PUT /api/items/<id>/options/<option_id>/customization-groups` (`action` add/remove/set); the item's other routes treat them as read-only and a whole-`options[]` resubmission keeps them. `src/business_logic/catalog/customization_library.py` is the one place that answers "which groups may this order line use" (`groups_for(item, option_id)`: the groups of every category the item is in, less the item's exclusions, + the item's groups + the selected option's), used by `OrderLogic` (validate, price, snapshot) and `order_service`; `present()` merges library groups into the item's `customization_groups[]` on every read (`library: true`, `option_ids`). Order snapshots are unchanged, so a group edit never changes a placed order. An inline `customization_groups[]` in an item create/update body is converted to library groups and linked (`customization_library.create_inline`); the nested `/api/items/<id>/customization-groups...` routes create and edit library groups (creating links the new group to the item). Decisions (owner, 2026-12-16): links to inactive or deleted items are kept and ignored, never cascaded away (reactivation brings the groups back); a group with no active item is reported `orphaned` by `usage`, not deactivated; editing a shared group affects every item that uses it (the console should show `usage` and offer `duplicate`). **Category level (phase 2, built):** `Category.customization_group_ids` (read-only on the category routes, changed by `PUT /api/categories/<id>/customization-groups`) offers groups on every item of the category; an item opts out with `PUT /api/items/<id>/excluded-customization-groups` (`Item.excluded_customization_group_ids`; never hides the item's own or an option's link); reads mark `from_category`, `usage` lists `categories` / `via_category`. Design: `docs/new/CUSTOMIZATION_GROUP_LIBRARY_REQUEST.md`.

**Item in several categories (built, `docs/ITEM_MULTI_CATEGORY_REQUEST.md`):** `Item.category_id` + `sort_order` stay the primary; further categories are `Item.extra_categories` (typed `ItemCategory(category_id, sort_order)`, same write as the item, no join table). Always read membership through `Item.category_ids` / `in_category()` / `position_in()` and list a category's items with `item_logic.items_of()` (never `find_by_attribute("category_id")`, which sees only the primary). `category_ids` is accepted on create/update; `PUT /items/update/category` takes `category_ids` + `action`; a category's list shows each item at its position there; lines carry `category_ids` so a `category` discount matches any of them; purge is refused while any item is a member. The `CustomizationGroups` table must exist before this code is deployed (`POST /api/platform/setup-db`).

### Item Customization System

Items support a flexible customization model for pick-your-own box products (macarons, pastry boxes, etc.) and any multi-industry configuration scenario.

**Model classes:**
- `CustomizationGroup` (`src/models/catalog/customization_group.py`, its own table) — a named group of choices (e.g. "Flavor Selection"), linked to items and options by id.
- `CustomizationChoice` — a single selectable option within a group (e.g. "Madagascar Vanilla"). Embedded in `CustomizationGroup.choices[]`.
- Postman: `postman/nahoana-tenant-db.customization-groups.collection.json`, plus `users`, `audit`, `tenants` collections.

**`CustomizationGroup` fields:**

| Field | Default | Meaning |
|---|---|---|
| `customization_group_id` | auto-generated | Unique ID |
| `name` | — | Display name (e.g. `"Flavor Selection"`) |
| `type` | `"slot_fill"` | `"slot_fill"` (pick N total) · `"multi_select"` (pick any combination) |
| `is_required` | `true` | Whether the customer must submit this group |
| `min_quantity_per_choice` | `1` | Minimum quantity of the **same** choice a customer can pick (almost always `1`) |
| `max_quantity_per_choice` | `null` | Maximum quantity of the **same** choice (e.g. `3` = at most 3× the same flavor; `null` = no repeat limit) |
| `sort_order` | `0` | Display order |
| `status` | `"active"` | `"active"` or `"inactive"` |
| `choices` | `[]` | List of `CustomizationChoice` objects |

**`CustomizationChoice` fields:**

| Field | Default | Meaning |
|---|---|---|
| `choice_id` | auto-generated | Unique ID |
| `name` | — | Display name (e.g. `"Madagascar Vanilla"`) |
| `price_modifier` | `"0.00"` | Added to the option base price when this choice is selected (supports negative) |
| `sort_order` | `0` | Display order |
| `status` | `"active"` | `"active"` or `"inactive"` |

**`ItemOption.capacity`** — when set, the total sum of all selection quantities submitted for a group must equal this value exactly. This is how "Box of 6" enforces exactly 6 flavor slots. Set on the `ItemOption`, not the group, because capacity varies by box size.

**Correct data modelling for pick-your-own boxes:**
```
ItemOption (e.g. "Box of 6")
└── capacity: 6            ← total selections must sum to 6

CustomizationGroup (e.g. "Flavor Selection")
├── min_quantity_per_choice: 1    ← can't pick 0 of a flavor
├── max_quantity_per_choice: 6    ← can pick all 6 as the same flavor (null = same effect)
└── choices: [Madagascar Vanilla, Strawberry, ...]
```

**Validation** (`OrderLogic.validate_customizations` in `src/business_logic/sales/order_logic.py`):
1. All required groups must be present in the submission.
2. Unknown or inactive groups/choices are rejected.
3. If the selected `ItemOption` has `capacity` set, `sum(selection.quantity)` across all selections for that group must equal `capacity` exactly.
4. Each individual selection quantity must be `>= 1`.
5. `min/max_quantity_per_choice` constrains repetition of the **same** choice only — not the group total. Do not store box size ranges in these fields.

**Endpoints** (`src/handlers/crud/item_management.py`):
- `POST /api/items/<item_id>/customization-groups` — create a group with initial choices
- `GET /api/items/<item_id>/customization-groups` — list all groups
- `PUT /api/items/<item_id>/customization-groups/<group_id>` — update group metadata (choices immutable via this endpoint)
- `DELETE /api/items/<item_id>/customization-groups/<group_id>` — deactivate group
- `POST /api/items/<item_id>/customization-groups/<group_id>/choices` — add choice(s); accepts single object or array
- `PUT /api/items/<item_id>/customization-groups/<group_id>/choices/bulk-update` — upsert multiple choices in a single DynamoDB write; match by `choice_id` (patch) or omit/`"new"` (create); partial-success with `errors[]`
- `PUT /api/items/<item_id>/customization-groups/<group_id>/choices/<choice_id>` — update a single choice
- `DELETE /api/items/<item_id>/customization-groups/<group_id>/choices/<choice_id>` — deactivate a choice

**Order item customizations** (`OrderItem.customizations`): snapshotted at order time via `OrderLogic.snapshot_customizations()` so group/choice names are frozen even if the item master changes later. Shape:
```json
[{
  "customization_group_id": "custgroups_xxx",
  "group_name": "Flavor Selection",
  "selections": [
    { "choice_id": "custchoices_xxx", "choice_name": "Madagascar Vanilla", "quantity": 2 }
  ]
}]
```

**Price resolution** (`OrderLogic.resolve_customization_price`): `final_price = option.price + sum(choice.price_modifier × quantity)` across all selections. Called at order create/update when both `option_id` and `customizations` are present.

Each table runs independently; a single failure is collected in `errors[]` without aborting the rest.

**Response shape:**
```json
{
  "status": "success",
  "tables": [
    { "table": "Categories", "status": "created" },
    { "table": "Items", "status": "skipped", "reason": "table exists and has data" }
  ],
  "errors": []
}
```

### Category & Item Sort Order

`Category` and `Item` both carry a nullable `sort_order` (int). Request/gap
detail: `docs/CATEGORY_ITEM_SORT_ORDER_REQUEST.md`.

- `GET /api/categories/list`, `GET /api/items/list`, and
  `GET /api/items/list/category/<category_id>` always sort ascending by
  `sort_order`, with name-alpha as the tiebreak when `sort_order` is
  `null`/equal. `null` rows sort after any row with an explicit value.
  `Item.sort_order` is only meaningful within one `category_id` — no
  cross-category uniqueness is enforced.
- Because ordering must hold across pages and neither `list_page` nor
  `list_page_by_gsi` support server-side ordering, all three endpoints
  always run the full-scan-then-sort offset-cursor path (previously used
  only when `q`/`status` filters were present) — there is no
  DynamoDB-paginated fast path for these three anymore.
  `GET /api/items/list/category/<category_id>` uses
  `ItemDAO.find_by_attribute("category_id", ...)` instead of the
  `CategoryIndex` GSI query for the same reason.
- **Append-to-end on create**: `POST /api/categories/create` /
  `POST /api/items/create` (and their bulk-create counterparts) default an
  omitted `sort_order` to `max(sort_order in scope) + 1` (`0` if the scope
  is empty) — never `0` outright, so a newly created row never jumps to
  the front. Scope is global for categories, per `category_id` for items.
- **Reorder**: `PUT /api/categories/bulk-update` / `PUT /api/items/bulk-update`
  — already genuine partial-field updates before this change (confirmed,
  not modified) — are the intended drag-and-drop mechanism: send just
  `{id, sort_order}` pairs per moved row.
- `GET /api/items/<item_id>/customization-groups` sorts groups ascending by
  `sort_order`, and each group's `choices` array ascending by `sort_order`,
  on every read. The write side already stored the field correctly; this
  was a read-side-only gap.
- **Backfill**: existing rows have `sort_order = None`. Run
  `scripts/backfill_sort_order.py` once per environment after deploy — it
  assigns `sort_order` to any row that doesn't already have one, ranked by
  name-alpha (globally for categories, per `category_id` for items, per
  `item_id` for options — see below). Idempotent — rows that already have
  an explicit `sort_order` are left untouched, so it's safe to re-run.
- **`ItemOption.sort_order`** (Gap 4, scope extension): same nullable-int,
  append-to-end-on-create, name-alpha-tiebreak-on-read convention, scoped
  within one `item_id` (an option's order only matters among its own
  item's other options). Settable via `POST /api/items/create` (inline
  `options[]`), `POST /api/items/create-item-option`,
  `PUT /api/items/update-item-option/<item_id>`, and
  `PUT /api/items/update/<item_id>` (the full-`options[]`-resubmission path
  the admin console already uses on every item edit save — no new endpoint
  needed there, the existing naive `setattr` update already round-trips
  whatever `sort_order` each option carries). `Item.to_dict()` always
  returns `options[]` sorted ascending by `sort_order` via
  `Item._sorted_options()` — applies uniformly to every endpoint that
  returns an Item, not a separate opt-in. `_assign_option_append_sort_order()`
  / `_assign_new_option_sort_order()` in `item_management.py` compute the
  append-to-end default for whole-item-create and add-options paths
  respectively; `_update_item_cmp()`'s upsert path computes it inline.
  `scripts/backfill_sort_order.py`'s `backfill_item_options()` covers
  existing rows.

### Inquiry Flow

`POST /api/notifications/inquiry` accepts a custom-product / contact-us inquiry from the shop front, persists it to the `Inquiries` DynamoDB table, then **fire-and-forgets** two transactional emails. Email failures never surface to the caller or affect the `201` response.

**Model** (`src/models/customer/inquiry.py`): `Inquiry` — stored in the `Inquiries` table with primary key `inquiry_id`.

Key fields:
- `received_at` — when the request arrived (set server-side, not from payload)
- `internal_email_status` / `internal_email_sent_at` — outcome of the boutique notification email
- `customer_email_status` / `customer_email_sent_at` — outcome of the customer confirmation email
- Email status values: `"pending"` → `"sent"` or `"failed"` (`InquiryEmailStatus` in `src/models/customer/inquiry.py`)

**Email templates**:
- `src/email_template/inquiry_internal.py` — boutique notification sent to the tenant's `email.orders_group` (falls back to `store.email`)
- `src/email_template/inquiry_confirmation.py` — customer confirmation sent to the submitter's email

**Settings used** (tenant settings, Phase 2): `store.email` (recipient for internal notifications), `store.name`, `email.custom_product_subject` (default `"Custom Order Inquiry"`).

**Admin read endpoints**:
- `GET /api/notifications/inquiries` / `GET /api/notifications/inquiries/list` — paginated list (supports `?limit` / `?cursor`; both URLs are equivalent)
- `GET /api/notifications/inquiries/<inquiry_id>` — single record

### Payment Flow

`POST /api/payments/create` resolves and access-checks the order/invoice,
then delegates to `PaymentLogic.create_payment(data, order, invoice)`
(`src/business_logic/sales/payment_logic.py`) — the shared payment-creation
business logic also used by the pay-link payments endpoint (see "Pay-Link
Payment Flow" below). `PaymentLogic.create_payment`:
1. Rejects (`409`, `PaymentRejectedError`) if `PaymentLogic.is_payable(order,
   invoice)` is false — `order.status == Canceled` or `invoice.status` in
   `{Cancelled, Refunded, Credited}`. Money is never accepted into a dead
   order/invoice.
2. Rejects (`409`, `code: "duplicate_transaction"`) if a non-refund,
   `Completed` payment already exists with the same `transaction_number`
   (`TransactionNumberIndex` GSI). This lookup is only a fast path — see
   "Atomic duplicate rejection" below.
3. Computes the outcome via `OrderLogic.compute_payment_outcome(...)`, saves
   the `Payment`, then marks the linked invoice `Paid`/`Pending` and updates
   the order status accordingly. If either subsequent save fails, an
   unclaimed payment is deleted (compensation); a claimed one is kept.
4. Sends an internal notification email to the tenant's `email.orders_group` (falls back to `store.email`) with full order, invoice, client, and payment details (HTML + plain-text). This step is **fire-and-forget** — wrapped in its own `try/except` so any email failure is logged but never surfaces to the API caller or rolls back the payment.
5. Sends a customer receipt email to the client's email address (same fire-and-forget block).

Route handlers stay responsible for their own auth gate before calling
`PaymentLogic.create_payment` — `order_access_allowed(...)` for
`POST /api/payments/create`, `validate_pay_link_token(...)` for the
pay-link endpoint. `PaymentLogic` itself has no awareness of
`request`/`g`/scope.

**Atomic duplicate rejection** ([spec](docs/PAYMENT_INTEGRITY_BACKEND_REQUEST.md)).
For a non-refund, `Completed` payment with a `Helcim`/`Square`
`payment_source` and a non-empty `transaction_number`,
`PaymentDAO.save_with_claim()` writes a `PaymentClaims` row
(`txn#<number>`) and the `Payment` in one `TransactWriteItems`
(`transact_put()`), retrying `TransactionConflict`. Nothing with a side
effect may precede that write. Claims are never released. Store credit,
cash and e-transfer are not claimed (`STORE-CREDIT-<invoice_id>` is not
unique by construction). Because a claimed payment can't be re-submitted,
the invoice/order saves are retried and, if they still fail, the payment
stays and a `[payment_follow_up_failed]` critical log records the intended
statuses. `POST /invoices/<id>/reconcile-status` repairs only part of that
(it never advances an order from `Draft`/`Placed`/`Confirmed`); use
`PATCH /orders/<id>/override-status` for the rest.

Deploying to a new environment: the `PaymentClaims` table must exist before
the code does, or every gateway payment fails. Run
`scripts/backfill_payment_claims.py --env-file <file>` (creates the table,
backfills, reports duplicates) before **and** after the deploy. The Lambda
role needs `dynamodb:PutItem` and `dynamodb:GetItem` on `PaymentClaims`.
Offline check: `python3 tests/test_payment_integrity.py`.

**Email templates:**
- `src/email_template/order_payment_received.py` — `generate_order_payment_received_email(data)` — internal team notification. Takes `{order, invoice, payment, client, timestamp}`.
- `src/email_template/customer_payment_receipt.py` — `generate_customer_payment_receipt_email(data)` — customer receipt. Takes `{order, invoice, payment, client, timestamp}`.
- `src/email_template/order_confirmation.py` — `generate_order_confirmation_email(data)` — sent on order creation via `send_order_confirmation()` in `notification_management.py`. Takes `{order, client, summary, order_url}`. Includes a bilingual "not an invoice" notice banner.
- `src/email_template/order_updated.py` — `generate_order_update_email(data)` — same `{order, client, summary, order_url}` contract and layout as `order_confirmation.py`, "update" wording instead of "confirmation" so the two are distinguishable in an inbox. Sent fire-and-forget via `send_order_update_notification()` in `notification_management.py` from all three order-update handlers (`PUT /orders/update/<id>`, `.../items`, `.../tip`), gated behind the tenant setting `email.send_order_update` (default off). Since the real `access_token` can't be recovered post-creation, the "View my order" link uses a freshly minted `read`-scope derived order-view link token (`mint_order_link_token()`, TTL tenant setting `links.order_view_expiry_seconds`) instead — per the single-live-token design, this supersedes any previously issued order-view link for that order on every update send. If `ORDER_LINK_TOKEN_SECRET` isn't configured, the email still sends but without a link (logged as a warning) rather than failing the update request.

All three templates render flavor/customization selections beneath each line item. The `customizations` field on each summary/invoice line item is `[{"group_name": "...", "summary": "Choice A ×1, Choice B ×2"}]` — use `cg.get("summary")` to render it (do not iterate `selections`).

The `Payment` model maps the `"amount"` field from Helcim payloads to the internal `total` field. `payment_stage`, `payment_method`, and `discount` are also read from the payload.

`Payment.client_id` — denormalized field added in v1.6. Populated when the payment payload includes `client_id`, and carried forward from the original payment when creating a refund record. Older records may have `client_id = null`; the merge endpoint handles this by resolving payments via `order_id` (OrderIdIndex GSI) rather than relying on `client_id` alone.

`Payment.payment_source` — added in v1.7. Identifies the gateway or channel that processed the transaction. Used to determine the correct refund route. Carried forward automatically when a refund record is created. Older records may have `payment_source = null` — treat as unknown/manual. Defined in `PaymentSource` in `src/models/constants.py`.

**Valid `payment_type` values** (from `PaymentType` in `src/models/constants.py`):

| Constant | Value |
|---|---|
| `PaymentType.CREDIT_CARD` | `"Credit Card"` |
| `PaymentType.DEBIT_CARD` | `"Debit Card"` |
| `PaymentType.IN_PERSON` | `"Square (in-person card)"` |
| `PaymentType.CASH` | `"Cash"` |
| `PaymentType.ETRANSFER` | `"E-Transfer"` |
| `PaymentType.ACH` | `"ACH"` |

**Valid `payment_source` values** (from `PaymentSource` in `src/models/constants.py`):

| Constant | Value | Refund route |
|---|---|---|
| `PaymentSource.HELCIM` | `"Helcim"` | Reverse via Helcim API using `transaction_number` |
| `PaymentSource.SQUARE` | `"Square"` | Reverse via Square API |
| `PaymentSource.CASH` | `"Cash"` | Manual in-store cash return |
| `PaymentSource.ETRANSFER` | `"E-Transfer"` | Manual bank-side e-Transfer back to client |
| `PaymentSource.INTERNAL` | `"Internal"` | Internal adjustment (gift card, store credit, admin override) |

**Valid `payment_method` values** (`PaymentMethod`): `"Online"` · `"Offline"`

**Valid `payment_stage` values** (`PaymentStage`): `"Full"` · `"Partial"` · `"Refund"`

**Valid `payment_status` values** (`PaymentStatus`): `"Pending"` · `"Completed"` · `"Failed"` · `"Refunded"` · `"Canceled"`

### Refund Flow

There are two refund entry points — choose based on `payment_source`:

**`DELETE /api/payments/refund/manual/<payment_id>`** — legacy gateway-agnostic refund (original endpoint). Creates a refund record and cascades all status updates. Response includes `payment_source` so the caller knows which system to trigger the actual reversal on (Helcim API, Square API, or manual).

**`POST /api/payments/refund/manual/<payment_id>`** — manual/offline refund for `Cash`, `Square`, `E-Transfer`, and `Internal` sources. No gateway call is made — DB-only state update. Staff handle the physical reversal offline.

Both endpoints share the same cascade logic:
1. Gate on order status — only `Payment Received` or `Delivered` are allowed.
2. Block double-refund — reject if the payment is already `Refunded`.
3. Calculate refund amount as `invoice.total_before_charge` (charge_amount is non-refundable). Falls back to `payment.total - payment.charge_amount` when no invoice is linked.
4. Create a new refund `Payment` record with negative `total` and `payment_stage = "Refund"`. Carries `client_id` forward. `payment_source` is carried from the original on the DELETE endpoint; taken from the request body on the POST endpoint.
5. Cascade: original payment → `Refunded`, invoice → `Refunded`, order → `Canceled`.

The POST endpoint additionally:
- Validates `payment_source` is in the manual-only set (`Cash`, `Square`, `E-Transfer`, `Internal`). Returns 400 for `Helcim`.
- Requires payment `status = Completed` (not just "not Refunded").
- Returns 409 if invoice is already in a terminal state (`Refunded` or `Cancelled`) or order is already `Canceled`.
- Appends `reason` and `manual_ref` to `notes` on both the refund record and the original payment.
- Returns a concise summary (`refund_amount`, `payment_source`, `order_status`, `invoice_status`, `manual_ref`) rather than the full refund payment object.

### Pay-Link Payment Flow

A **separate, self-serve** payment namespace for the storefront's
customer-facing "pay balance" page — deliberately isolated from the
`X-Order-Token` gate used by every other order/invoice/payment endpoint,
since that flow can never obtain one (it's reached from a standalone
balance-reminder email, not a checkout session that captured an
`access_token`). Design rationale: `docs/PAY_LINK_ORDER_TOKEN_REQUEST.md`.
Implementation plan and review: `docs/archive/PAY_LINK_DB_LAMBDA_IMPLEMENTATION_PLAN.md`
/ `docs/archive/PAY_LINK_DB_LAMBDA_IMPLEMENTATION_PLAN_REVIEW.md`.

**Credential — `X-Pay-Link-Token`:** a self-describing `<exp>.<hmac>` token,
HMAC-SHA256-signed over `f"{invoice_id}:{order_id}:{exp}"` with
`PAY_LINK_TOKEN_SECRET` (`src/core/security/pay_link_access_control.py`). Unlike
`X-Order-Token` (a random opaque secret hashed and stored), nothing secret
is persisted for this token — only the current `exp` is stored, on
`Invoice.active_pay_link_exp`, so the token can be verified by recomputing
the HMAC rather than a stored-hash lookup.

**Endpoints** (`src/handlers/flow/pay_link_management.py`, blueprint
`pay_link_management`, prefix `/api/pay-link`):

| Endpoint | Auth | Purpose |
|---|---|---|
| `GET /api/pay-link/<invoice_id>/token?exp=<unix_ts>` | Admin key only — absent from `ECOM_ALLOWED_ROUTES` on purpose | Mints a new token, overwrites `invoice.active_pay_link_exp` (supersedes any prior token). `exp` must be in the future and within `MAX_PAY_LINK_TTL_SECONDS`. Rejects (`409`) if the invoice isn't payable (see below). |
| `GET /api/pay-link/<invoice_id>` | Ecom key + `X-Pay-Link-Token` | Read-only, narrow response: `{invoice: {invoice_number, balance_due, status}, order: {order_id, allow_partial_payment, status}, client: {first_name, last_name, email}}`. |
| `POST /api/pay-link/<invoice_id>/payments` | Ecom key + `X-Pay-Link-Token` | Body: `{amount, payment_source, transaction_number}` required — `payment_source` must be `Helcim` or `Square`; `payment_method` is always hardcoded `Online`; `order_id`/`invoice_id` come from the URL/token, never the body. Charges `min(amount, balance_due)`. Also accepts the same optional fee-breakdown + gateway-audit fields as `POST /api/payments/create` (`sub_total`, `tax`, `discount`, `charge_amount`, `charge_type`, `payment_type`, `transaction_ip`, `payment_datetime`, `status`, `notes`, `transaction_gateway_detail`) — forwarded into `payment_data` when present, so they're stored on the `Payment` record instead of only the aggregate `total`. See `docs/archive/PAY_LINK_PAYMENT_DETAIL_REQUEST.md`. |

**Token validation** (`validate_pay_link_token()`, shared by the read and
payments endpoints): rejects the admin scope outright (these two routes
accept only the ecom key + a valid token — staff use
`POST /api/payments/create` for manual entry instead), then checks header
presence, `<exp>.<hmac>` shape, expiry, invoice existence, HMAC match,
supersession (`invoice.active_pay_link_exp == exp`), and — for the read
endpoint's benefit, since it has no write of its own to gate on — whether a
`PayLinkConsumption` row already exists for `(invoice_id, exp)`. All failure
branches return the same generic `403` — never leak which check failed.

**Payability guard** (`PaymentLogic.is_payable`, shared with the general
payments endpoint): rejects if `order.status == Canceled` or
`invoice.status` in `{Cancelled, Refunded, Credited}`. Checked by the mint
endpoint (won't issue a link for a dead order/invoice) and defensively
again by the payments endpoint (in case the order/invoice died *after* a
link was already sent). All three of `DELETE /api/orders/cancel/<id>`,
`PATCH /api/orders/status/<id>`, and `PATCH /api/orders/<id>/override-status`
also revoke (`active_pay_link_exp = None`) any live pay-link the instant an
order becomes `Canceled`, via `_revoke_pay_link_if_canceled()` in
`order_management.py` — an issued link must not outlive the order it pays.

**Single-use enforcement — `PayLinkConsumption`:** a new table
(`src/models/sales/pay_link_consumption.py`, DAO
`src/dao/sales/pay_link_consumption_dao.py`), one row per *consumed* link,
composite key `(invoice_id, exp)`. Nothing is written at mint time — only
when a payment actually succeeds. The payments endpoint reserves the row
**before** attempting the charge via `PayLinkConsumptionDAO.create_if_absent(...,
condition_expr="attribute_not_exists(invoice_id)")` — a genuinely atomic
DynamoDB conditional write (`BaseDAO.create_if_absent` /
`put_item_if_absent()` in `dynamodb_service.py`), not a read-then-write
existence check, so two concurrent requests with the same token can't both
succeed. If the reservation succeeds but the payment itself then fails, the
reservation row is deleted (`PayLinkConsumptionDAO.hard_delete(...)`) so a
legitimate retry with the same still-live token is possible — the charge
never actually landed. If the payment succeeds, the row is updated
(ordinary, non-conditional write) with the real `payment_id` for audit.

**Config:** `PAY_LINK_TOKEN_SECRET` (no default — see Configuration table)
and `MAX_PAY_LINK_TTL_SECONDS` (default 30 days). Both endpoints check
`config.get("PAY_LINK_TOKEN_SECRET")` is set before doing any token work,
returning `500` if not — there's no app-startup validation hook in this
codebase to fail earlier than that.

### Test tenants (test function)

`alpha-bakery` (America/Moncton: `partial_payment`, `inventory`, `store_credit` on), `beta-bakery` (America/Halifax: all three off), `e2e-bakery` / `e2e-clothing` (Moncton), `e2e-brewery` (America/Vancouver), operator tenant `nahoana` (SUPER_ADMIN `nahoana-ops`). Definitions: `deploy/tenants/tenants.json`, `deploy/tenants/e2e.json`. When running `provision_tenant.py` against a test environment, export the env file into the shell first (`set -a; . ./.env.test; set +a`) and pass `--yes`: the script imports `src` before it reads `--env-file`.

### Invoice Email Routes

`POST /api/invoices/<id>/send` and `POST /api/invoices/<id>/send-balance-reminder` (MANAGER or above; never the storefront key) email the customer from staff action ([spec](docs/INVOICE_EMAIL_ROUTES_REQUEST.md), contract `V2-0.0.10`). Logic in `src/business_logic/customer/invoice_email_logic.py` (`InvoiceEmailLogic`), templates in `src/email_template/invoice_email.py` (`Language`, so French/English per `locale.locales`). They are **customer mail**: counted against `limits.emails_per_day` (`429`), sent from the tenant's own verified sender (never the shared one), no `email.send_*` switch. Same invoice + recipient within a minute is `409 DUPLICATE_SEND` (`AuthAttemptDAO.hit`; a failed send calls `AuthAttemptDAO.release` so the retry is allowed). Sending mints a fresh link (order-view `pay` scope for `/send`, `PayLinkLogic.mint` for the reminder), which retires the earlier one. The reminder needs feature `partial_payment`; refusals `NO_BALANCE_DUE`, `PARTIAL_PAYMENT_NOT_ALLOWED`, `INVOICE_NOT_PAYABLE` (409), amount rules via `PaymentIntent.rule_violation` (422). A failed send is `502 EMAIL_SEND_FAILED`. Audit: `invoice_emailed`, `balance_reminder_sent`. The pay-balance URL has no console `sig`. Offline check: `python3 tests/test_invoice_email.py`.

### Invoice Status Reconciliation

`POST /api/invoices/<invoice_id>/reconcile-status` — idempotent status-repair tool for an invoice whose `status`/`payment_stage` fields have drifted from its own payment records (e.g. a partial cascade failure). This is distinct from `POST /<invoice_id>/resync`:

| | `/resync` | `/reconcile-status` |
|---|---|---|
| Re-derives from | Linked order's current line items | Invoice's own existing payment records |
| Touches `items[]` / money fields | Yes | Never |
| Touches `status` / `payment_stage` | No (status untouched) | Yes — this is the whole point |
| Precondition | Order must be `Draft`; blocked (`409`) if any payments exist | Requires payments to exist |

Recomputes, in order: (1) each linked payment's `payment_stage` — walked oldest→newest by `payment_datetime`, the payment whose running total first reaches `invoice.total` becomes `"Full"`, all other `Completed` payments become `"Partial"`; (2) `invoice.status → "Paid"` only if the recomputed balance is `<= 0` and the current status isn't already terminal (`Paid`/`Refunded`/`Credited`/`Cancelled`); (3) `order.status` forward-only — advanced to `Payment Received` only if the order is currently at `Deposit Received` or `Payment Received` **and** step 2 just set the invoice to `Paid` in this call. An order already past `Payment Received` (or `Canceled`) is never regressed — a `skipped_reason` is returned instead. Safe to call repeatedly or speculatively: returns `"changed": false` with no writes when nothing is out of sync.

No per-route auth beyond the global `X-API-KEY` middleware — this backend has no role enforcement or audit-log infrastructure wired up (see "Authentication" above); both would be new infrastructure if ever required for this endpoint.

### Client Merge Flow

`POST /api/clients/<id>/merge` merges one or more duplicate client accounts into a single primary.

**Key behaviours:**
- Accepts `secondary_ids: ["id1", "id2", ...]` — any number of duplicates in one call. Legacy `secondary_id` (single string) is still accepted.
- All secondaries are **validated before any write** — if any fails the email-or-phone check, the whole request is rejected with no DB changes.
- **Atomic rollback** — if a write fails mid-merge, every already-saved order/invoice/payment has its `client_id` reverted to the original secondary before the 500 is returned. The secondaries are marked `merged` only at the end, in **one transaction with the `client_merged` audit event** (so a merge is on record exactly when it took effect); if that step or any earlier write fails the moved records go back, every secondary stays `active` and a failed `client_merged` event (`outcome: failure`) is recorded. At most 50 `secondary_ids` per call.
- Payments are collected via `OrderIdIndex` (by `order_id`) rather than by `client_id` so old records without `client_id` are not missed. A second pass also catches newer payments that carry `client_id` but have no linked order.
- Secondary records are **not deleted** — marked `status = "merged"`, `merged_into = primary_id` for audit.
- `GET /api/clients/list` excludes merged records by default. Pass `?include_merged=true` to include them.
- `GET /api/clients/id/<id>` returns a `duplicate_hint` field when another active client shares the same email or phone — `{ "client_id": "...", "match_reason": "email" | "phone" | "both" }`.
- `GET /api/clients/<id>/merge-preview` accepts multiple `?secondary_id` params (repeatable or comma-separated). Returns a `secondaries[]` array with per-record counts and `safe_to_merge`, plus a top-level `all_safe` boolean.

## Removed / Dead Code

The following were removed during cleanup — do not recreate them:

| Removed | Reason |
|---|---|
| `src/business_logic/old_order_logic.py` | Superseded by `order_logic.py` |
| `src/models/history.py` | Audit history feature never implemented |
| `src/services/s3_service.py` | S3 uploads not in use |
| `src/services/parameter_store_service.py` | Empty placeholder |
| `src/services/secretmanager_service.py` | Empty placeholder |
| `src/templates/` | HTML views from an abandoned SSR phase; this is a pure JSON API |
| `quart_app.py` — `require_api_key()` function | Duplicate of `check_api_key` `before_request`; never applied |
| `quart_app.py` — `add_header()` function | Was permanently commented out |
| `quart_app.py` — `SECRET_KEY`, `SESSION_TYPE`, `QUART_CSRF_SECRET_KEY` config | Sessions and CSRF not used |
| `require_auth` / `role_required` imports in handlers | Decorators defined but never applied to any route |
| `session_service` imports in `user_management.py` | Session-based auth calls were all commented out |
| `GET /api/users/resend-otp/<user_id>`, `GET /api/users/logout`, `user_id` on verify-otp / update-password | Replaced in Phase 4 by `POST /resend-otp {challenge_token}`, `POST /logout` and the token's own user. Do not reintroduce a bare `user_id` on an unauthenticated route. |
| `src/services/auth_service.py`, `src/services/session_service.py` | The `X-User-Id` / Quart-session helpers (`require_auth`, `role_required`), never applied to any route; deleted in Phase 4 step 4.1. Staff sessions come from the Phase 4 token design, not these. |
| `BaseModel.delete_item()` | Deleted by key with no tenant check, bypassing the DAO; nothing called it. Use `XxxDAO.hard_delete()`. |
| `BaseDAO.search_table()` / `BaseDAO.all()` | Empty stub / unused duplicate of `scan()`. |
| `BaseDAO.update()` | Dead and broken — mutated the class via `setattr(cls, ...)` instead of the instance passed in; nothing called it. `save()` remains the one write path; `create_if_absent()` was added alongside it for the one case (pay-link single-use) that needs a conditional write. |
| `X_API_KEY_ADMIN` / `X_API_KEY_ECOM` env keys | Replaced in multi-tenancy Phase 1 by per-tenant keys stored hashed in `TenantApiKeys`. Do not reintroduce a deployment-wide tenant key. |
| `Tenant.table_prefix`, `validate_table_prefix()`, `TenantPrefixError`, `allow_untagged_records`, `POST /api/setup-db`, `SETUP_COMPLETED` | Removed in Phase 3 (3.D5) with the move to shared tables keyed by `tenant_id`. Do not reintroduce per-tenant tables. |
| `BaseModel.table_name` and its import-time `TABLE_PREFIX` prefixing (`__init_subclass__`) | Replaced in Phase 1 by `base_table_name` + per-request `get_table_name()`. Removed rather than kept as an alias so a stale reader fails loudly instead of hitting an unprefixed table. |

## End-to-end scenarios (`scripts/e2e/`)

Three example tenants (`bakery`, `clothing`, `brewery`: different features on and off), a catalogue for each, and about 250 scripted requests per tenant in ten phases (tenant, catalogue, search and lists, updates, inventory, orders, invoices and payments, refusals and isolation, reports, staff roles). Each step states its expected status (and `error_code`); expected refusals count as passes. `scripts/e2e/run.py` runs them against the test function and writes the request/answer transcript, `report.md` and `.http` files (httpYac) to `e2e-output/` (git-ignored); `tests/test_e2e_scenarios.py` rehearses the same scenarios offline. Tenants and staff users are created with the real scripts (`scripts/e2e/tenants.py` writes `deploy/tenants/e2e.json`, then `provision_all.py --keys-only` to generate the keys locally, `provision_all.py` to deploy, then `scripts/e2e/set_passwords.py`). How to run and read them: [docs/HOWTO/HOWTO_E2E_SCENARIOS.md](docs/HOWTO/HOWTO_E2E_SCENARIOS.md); every step by phase: [docs/E2E_SCENARIO_GUIDE.md](docs/E2E_SCENARIO_GUIDE.md) (generated by `scripts/e2e/build_guide.py`; rebuild after changing the scenarios). The first run found four places where the API accepted what it should refuse (unknown category on an item, a manual stock loss below zero, an order for an unknown client, a delivery outside the area priced with no charge); all four are fixed (`404`, `409 INSUFFICIENT_STOCK`, `404`, `422 OUTSIDE_DELIVERY_AREA`) and are now ordinary scenario checks, see [docs/E2E_FINDINGS.md](docs/E2E_FINDINGS.md). A behaviour that looks wrong is recorded as a `FINDING Fn` step first, fixed separately. `tests/live_staff_check.py` runs the staff sign-in against the deployed test function with a real emailed code (two steps: `--step login`, then `--step verify --otp <code>`). The scripts are never packaged into the Lambda zip.

## API Contract Sync

**`API_CONTRACT_V2.md` (document version `V2-MAJOR.MINOR.PATCH`, from `V2-0.0.1`) is now the contract.** It is generated: run `python3 scripts/build_contract.py` (routes, roles, schemas from the code; hand-written text in `docs/contract_v2/overview.md` and `docs/contract_v2/notes/*.md`; recorded examples in `docs/contract_v2/examples.json`, refreshed by running `tests/test_postman_collections.py` with `CAPTURE_EXAMPLES=<file>` (then copy it over `docs/contract_v2/examples.json`, credentials already redacted)). `tests/test_api_contract_v2.py` fails when the file is stale. After any API change: rebuild, bump the version table in the overview (MAJOR breaking, MINOR additive, PATCH text only), and copy `API_CONTRACT_V2.md` to the consumer repos. What consumers must do: `docs/CONSUMER_UPDATE_V2.md`. `API_CONTRACT.md` below is frozen at 7.40 and no longer copied.

**Every contract version bump also updates the Postman collections** (owner rule, 2026-12-21): for each new or changed route or field add or change the request in `scripts/postman/<resource>.py`, regenerate only the collections you touched with `python3 scripts/build_postman.py <name> ...` (not all: `platform` has a hand-added section the generator would drop), and run `python3 tests/test_postman_collections.py <name>`. Then copy `API_CONTRACT_V2.md` **and the Postman collections** to `nahoana-tenant-admin` (owner rule, 2026-12-22): `rsync -a --exclude local/ postman/ ../nahoana-tenant-admin/postman/`. Copy only: never commit or push in `nahoana-tenant-admin` or any other repo unless the owner says so explicitly (owner rule, 2026-12-22). `tests/test_postman_route_coverage.py` fails when a mounted `/api/...` route has no request in any collection (the `UNCOVERED` list is old debt: it may only shrink, never gain a new route), the same way `tests/test_api_contract_routes.py` guards the contract.

Legacy V1 rules (frozen file): `API_CONTRACT.md` in this repo was the source of truth. **After every new endpoint or any change to an existing endpoint's request/response shape**, copy the updated file to this backend's consumer repo:

```
nahoana-core-front/API_CONTRACT.md   (../nahoana-core-front)
```

Never copy it into Sweet Vanilla's repos (`sw-admin-console`, `sw-shop-front-lambda`); they follow `sw-db-lambda`'s contract. A multi-tenant admin console doesn't exist yet; add it here when it does.

**The contract lists every route, every method and every alias** (a BFF may depend on a legacy URL or a PUT's POST twin): each mounted `BaseHandler` resource section carries the table printed by `python3 scripts/route_table.py <name>` between `<!-- route-table:<name> -->` markers, and `tests/test_api_contract_routes.py` fails when it is stale. A legacy URL kept only for compatibility is declared in `route_manifest.json` `routes` (`{"v1": {"deprecated_on": "YYYY-MM-DD", "replaced_by": "/api/..."}}`, optional `sunset`) so callers get `Deprecation`/`Link` headers; the table shows it.

Also add a revision-history row (version, date, author, one-line summary) to the `## Revision History` table at the top of `API_CONTRACT.md` before copying.

**"Update all documents" rule (owner, 2026-12-22).** When the owner asks to update or document all changes, update **every related document** (the contract and its notes, the spec/request docs under `docs/`, `DB_TEAM_QUESTIONS.md`, HOWTOs, `WORK_STATE.md`, `TODO.md`, this file, Postman) and **update each document's header for history**: the status line or revision/history table at the top gets the date and a one-to-two sentence synopsis of what changed, so a reader can tell from the header alone whether the document is current. A stale status line ("not deployed", an old contract version) counts as a missed update. Documents in other repos are only copied, never committed (see the Postman rule above).

## Documentation Sync Rule

Whenever `API_CONTRACT.md` — or any other doc in this repo (this file, `TODO.md`, files under `docs/`) — is updated, **this file (`CLAUDE.md`) must be updated in the same change** if the update affects anything CLAUDE.md documents (endpoints, config, architecture, flows, conventions). Don't let CLAUDE.md drift out of sync with the docs it's meant to summarize.

**Spec doc per request**: for each non-trivial feature/bugfix request, write a spec doc under `docs/` (e.g. `docs/FIX_<SHORT_NAME>.md` or `docs/<FEATURE_NAME>_REQUEST.md`, matching the existing naming pattern in that directory) capturing the request, the gap/bug found, the requested change, and the acceptance criteria. Reference the new doc from the relevant CLAUDE.md section (or add one) so future work can find the rationale without digging through git history or chat logs.

## Lambda Deployment

`build_lambda.sh` installs dependencies into `lambda_package/`, copies source files, zips everything into `lambda_deploy.zip`, and deploys the **same zip** to one or both target functions via `aws lambda update-function-code`. The production entry point is `handler = Mangum(app)` in `quart_app.py`.

**Built for Lambda, not the build machine** (Phase 3 record 3.D3). Dependencies are installed as Linux wheels for the functions' runtime (`LAMBDA_PYTHON=3.15` in the script): `pip3 install --python-version 3.15 --implementation cp --abi cp315 --platform manylinux2014_<arch> --platform manylinux_2_28_<arch> --only-binary=:all:`. Binary only: a compiled dependency with no 3.15 Linux wheel fails the build instead of shipping a macOS `.so`. The architecture comes from `--arch x86_64|arm64`, else from the target functions (read-only `get-function-configuration`; every target must match it and run `python3.15`, since one zip goes to all of them), else `x86_64` for a build-only run. Both functions are `x86_64` today. Before zipping, every compiled file must be named `*.cpython-315-<arch>-linux-gnu.so` (or `*.abi3.so`, or sit in a bundled `*.libs/` directory) and be an ELF file for that architecture; anything else stops the build. `requirements-prod.txt` is pinned to versions that have 3.15 Linux wheels; check again before bumping one. Changing the functions' runtime means changing `LAMBDA_PYTHON` too.

**Dependencies** (`requirements-prod.txt`, pinned: `quart`, `mangum`; `requirements.txt` adds `boto3` and `python-dotenv` for local runs). `boto3`/`botocore` and `quart-cors` are intentionally excluded:
- `boto3` is pre-installed in the Lambda Python runtime — do not add it back to `requirements.txt`. The build script also explicitly strips `boto3/`, `botocore/`, `s3transfer/`, and `quart_cors/` from `lambda_package/` as a safety net in case a transitive dependency pulls them in.
- `quart-cors` was removed — CORS is a browser mechanism and this API is never called directly from a browser. Postman/EchoAPI do not enforce CORS.

**Two-step deploy — test then prod (gated).** A deployment has a prod function (`--func_name`) and a test function (`--test_func_name`, default `test-<func_name>`), both in `--region` (see `docs/archive/TEST_LAMBDA_TABLE_PREFIX_REQUEST.md` for the original design). No function exists yet for this repo; see `WORK_STATE.md`. One build produces one zip; the script deploys it to the test function automatically, then only deploys to prod behind an approval gate:

```bash
./build_lambda.sh [deploy] [func_name] [region]                     # legacy positional — pinned to --stage prod
./build_lambda.sh --build true|false --deploy true|false \
  --stage test|prod|both --func_name <name> --test_func_name <name> \
  --region <region> --approve_prod true|false \
  --env_action push|add-missing|diff|skip                           # named flags
```

| Positional | Flag | Default | Description |
|---|---|---|---|
| 1 | `--deploy true\|false` | `true` | Pass `false` to build without deploying |
| 2 | `--func_name <name>` | _(none — required to deploy or sync env)_ | Prod Lambda function name. `sw-db-lambda` and `test-sw-db-lambda` are refused. |
| 3 | `--region <region>` | `ca-central-1` | AWS region, shared by both functions |
| — | `--stage test\|prod\|both` | `both` | Which function(s) to deploy the built zip to. Legacy positional invocations force this to `prod` (old single-function behavior, unchanged). |
| — | `--test_func_name <name>` | `test-<func_name>` | Test Lambda function name. |
| — | `--approve_prod true\|false` | _(unset)_ | Gates **both** the prod code deploy and the prod env var sync (whichever is actually requested this run) behind one approval decision — so `--deploy false --env_action push --stage prod` still requires it. `true` approves without prompting (CI); `false` skips without prompting; unset prompts interactively — type `yes` to proceed, anything else (or no TTY) skips it. **The test deploy/sync never prompts** — only prod is gated. |
| — | `--compile true\|auto\|false` | `true` | Ships precompiled bytecode (`__pycache__/*.pyc`, unchecked-hash) for the app and every dependency, so a cold start does not recompile every module (Lambda's `/var/task` is read-only). Measured on the full dependency set: import about 2.7 s without, about 1.2 s with. The bytecode must come from the runtime's own Python (`python3.15` on PATH, else the `public.ecr.aws/lambda/python:3.15` image through docker). `true` (default) fails the build when neither exists; `auto` warns and ships sources only; `false` skips. After compiling, every `.pyc` is checked for the runtime's magic number and the unchecked-hash flag. Bytecode does not depend on the CPU, only on the Python version; the Linux x86-64 guarantee comes from the manylinux wheels for the architecture read from the target function and the ELF check of every `.so`. A pyc from another Python version is ignored by the interpreter, so a wrong compiler costs speed, never correctness. Tests and scripts are never in the zip. |
| — | `--keep_sources true\|false` | `false` | When bytecode was compiled, the `.py` files are removed from the zip and only `.pyc` ships (compiled with `-b`, so each `<name>.pyc` sits where `<name>.py` was; Python imports sourceless modules from there). Zip 3.9 MB to 2.7 MB. Tracebacks lose source lines. Data files (JSON) stay. Ignored with `--compile false`. |
| — | `--smoke true\|false` | `true` | After each function's deploy, invokes `GET /api/health` on it (API Gateway v2 event through Mangum) and fails the script unless it answers `200 {"status":"ok"}`. Catches a broken import at once. |
| — | `--build true\|false` | `true` | Pass `false` to skip packaging entirely. Forces `--deploy` off (no zip to push). Env sync below is unaffected — `--build false --env_action diff` syncs env vars only, no build/deploy. |
| — | `--arch x86_64\|arm64` | _(read from the target functions; `x86_64` for build only)_ | Architecture of the Linux wheels installed. Every deploy target must match it. |
| — | `--env_action <mode>` | `skip` | See below. `--sync_env true\|false` is kept as a legacy alias for `push`/`skip`. |

```bash
./build_lambda.sh --stage both                        # build once, auto-deploy test, prompt before prod
./build_lambda.sh --stage test                         # test only, never touches prod
./build_lambda.sh --stage both --approve_prod false    # CI: always test, never prod without the flag
```

**Env var sync** (`--env_action`, backed by `scripts/sync_lambda_env.py`): syncs an env file against the target function's environment variables, once per stage selected by `--stage` (independent of whether the deploy step actually ran — safe to call with `--build false`). Prod syncs from `.env` and reuses the same `--approve_prod` decision as the prod code deploy (see above) — an env-only run against prod still needs approval. Test syncs from `.env.test` if present (falls back to `.env` with a warning, since plain `.env` won't carry `TABLE_PREFIX=test_`) — never gated, since the test function is the disposable target.

| Mode | Behavior |
|---|---|
| `push` | Merge the env file into Lambda's env vars. Local values win on conflict; keys that only exist on Lambda are preserved (never clobbered). |
| `add-missing` | Add only keys present in the env file but missing on Lambda, seeded with an **empty placeholder** — doesn't push real values blind. |
| `diff` | Walk every differing/missing key and prompt per key: keep local, keep remote, delete, or type a brand-new value (written to **both** the env file and Lambda). One confirmation before anything is written. |
| `skip` | Default — env vars untouched. |

Uses `aws lambda get-function-configuration` / `update-function-configuration` with a JSON `file://` payload (not the CLI's comma-delimited `Variables={...}` string, which breaks on values containing commas or quotes).

`.env.test` (gitignored, same as `.env`) is the test function's env file — `ENVIRONMENT=production` (real AWS DynamoDB, not a local endpoint) with `TABLE_PREFIX=test_` so it reads/writes an isolated set of tables. See the `TABLE_PREFIX` row in Configuration and `docs/archive/TEST_LAMBDA_TABLE_PREFIX_REQUEST.md`.
