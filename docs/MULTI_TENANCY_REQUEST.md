# Multi-Tenancy: One Shared Lambda, Shared Tables (Request & Design)

> **Superseded in part (2026-12-07):** this doc was written for one set of tables
> per tenant. The owner clarified that **all tenants share each table** and records
> are told apart by `tenant_id`, which is now part of every table and index key.
> Wherever this doc says "tables per tenant", "`table_prefix`" or
> "`allow_untagged_records`", read the [Phase 3 record](multi-tenancy/PHASE_03_PROVISIONING_AND_TEST_ENV.md)
> (3.8, 3.D5) instead. The rest of the design (credential → tenant, fail closed,
> settings, record check) is unchanged.

> Status: **Design for review, not implemented.** This repo (`nahoana-tenant-db`) was seeded
> from Sweet Vanilla's `sw-db-lambda` at commit `e180593`. Multi-tenancy is built **here**;
> `sw-db-lambda` is not changed. No multi-tenancy code until the owner approves this doc.
> **Phases, scope and exit criteria: [MULTI_TENANCY_ROADMAP.md](MULTI_TENANCY_ROADMAP.md).**

## Request

Sweet Vanilla's backend (`sw-db-lambda`) serves one business. We expect more
businesses ("tenants"): **2–10 within the next 12 months, onboarded by us**
(no self-serve signup). The owner decided (2026-12-07) **not to change
`sw-db-lambda`**. Instead this new repo, forked from it, becomes the
multi-tenant backend. Sweet Vanilla keeps running on `sw-db-lambda` and moves
here later, once this backend is proven. Requirements:

1. **One deployed Lambda serves every tenant.** No new function, `.env` or
   deploy target per business.
2. **Each tenant's API calls are told apart reliably**, with no way for one
   tenant to act as another.
3. **Each tenant's records are kept apart.** One tenant must never read,
   write, list or count another tenant's clients, orders, invoices,
   payments, items and so on.
4. **Sweet Vanilla can migrate later without data changes.** Its tables,
   payloads, token formats and links must stay usable from this backend
   (see "Sweet Vanilla migration" below). Until then, nothing here touches
   Sweet Vanilla's resources.

## Gaps found

The seeded codebase is single-tenant in three places.

### 1. Table names are fixed when the Lambda starts

Each model declares a class attribute such as `table_name = "Orders"`.
`BaseModel.__init_subclass__` (`src/models/base_model.py:15-29`) adds
`TABLE_PREFIX` **once, at import time**. About 25 call sites then read
`cls.table_name` directly:

- `src/dao/base_dao.py`: `_cache_ns`, `batch_get`, `hard_delete`, …
- `src/services/dynamodb_service.py`: `get_table()` and others
- `src/business_logic/db_setup.py`
- `BaseModel.delete()` and `BaseModel.generate_object_id()`

So one running Lambda can only ever see one set of tables. `TABLE_PREFIX`
already separates *environments* (test and prod, see
`docs/archive/TEST_LAMBDA_TABLE_PREFIX_REQUEST.md`), but it can't separate tenants
inside one deployment.

### 2. Business settings are global

The module-level `config` dict (`src/config/config.py`) holds values that
belong to the business, not the platform:

| Setting | Read in |
|---|---|
| `STORE_NAME`, `STORE_EMAIL`, `SES_SOURCE_EMAIL` | `notification_management.py`, `email_service.py` |
| `STORE_ADDRESS` (lat/long, street, …) | `order_logic.py`, `delivery_management.py`, `address_calc.py` |
| `NB_TAX_RATE`, `DELIVERY_TAXABLE`, `TIP_TAXABLE` | `order_logic.py` |
| `DELIVERY_PRICING` | `order_logic.py`, `delivery_management.py` |
| `ORDER_NUMBER_TENANT_PREFIX` | `base_model.py` |
| `SEND_ORDER_CONFIRMATION_EMAIL`, `SEND_ORDER_UPDATE_EMAIL` | `notification_management.py` |
| `ADMIN_URL`, shop/order-view URL | `notification_management.py`, `user_management.py` |
| `PAY_LINK_TOKEN_SECRET`, `ORDER_LINK_TOKEN_SECRET` | `pay_link_access_control.py`, `access_control.py` |

There are about 21 reads in total. The email templates
(`src/email_template/*`) also hardcode "Sweet Vanilla" branding, URLs and
colours in about 42 places.

### 3. API keys don't identify a business

`check_api_key()` (`quart_app.py:70`) compares the `X-API-KEY` header
against two keys captured at import (`ADMIN_API_KEY`, `ECOM_API_KEY`). It
sets `g.api_scope` (`admin` or `ecom`) but has no idea **which business**
is calling.

## Options considered

| Model | Summary | Decision |
|---|---|---|
| **Change `sw-db-lambda` in place** | Add multi-tenancy to Sweet Vanilla's live backend. | Rejected by the owner. Sweet Vanilla's production backend stays untouched; multi-tenancy is built and proven in this fork first. |
| **Lambda per tenant (silo)** | A new function with `TABLE_PREFIX=acme_` and its own `.env`. Mostly works today. | Rejected. Operational cost grows linearly (deploys, env files, secrets per tenant), and it doesn't meet requirement 1. |
| **Shared Lambda, shared tables (pool)** | Every record and every GSI key gets a `tenant_id`. | Rejected. It means rewriting every key, GSI and stored record, and one missed filter leaks data across tenants. Too risky for 2–10 tenants. |
| **Shared Lambda, tables per tenant (bridge)** | One deployment. The API key resolves the tenant, and the tenant's prefix picks its own physical tables. | **Chosen.** Strong physical isolation, no change to keys, GSIs or stored data, and no migration for Sweet Vanilla. |

## How tenants are told apart

**Every tenant has its own API keys, and each key belongs to exactly one
tenant.** Callers never send a tenant ID; the key alone decides. Because of
that, a tenant can't be spoofed by setting a header or a body field.

| Tenant | Admin key (admin console) | Ecom key (storefront) | Table prefix |
|---|---|---|---|
| Acme (example) | `sk_…` (Acme admin) | `sk_…` (Acme ecom) | `acme_` |
| Bakery B (example) | `sk_…` (B admin) | `sk_…` (B ecom) | `bakeryb_` |
| Sweet Vanilla (after migration) | new keys issued at migration | new keys issued at migration | its own prefix; data copied in at migration |

Request flow:

```
GET /api/orders/list
X-API-KEY: <Acme admin key>
        │
        ▼
check_api_key()
  1. sha256(key) ──► TenantApiKeys  ──► { tenant_id: "acme", scope: "admin", status: "active" }
  2. tenant_id   ──► Tenants        ──► { table_prefix: "acme_", status: "active", settings: {...} }
  3. g.api_scope = "admin"; g.tenant = <Acme>; tenant contextvar = <Acme>
        │
        ▼
handler ─► OrderDAO.list_page() ─► table "acme_Orders"
```

- An unknown or revoked key, or a suspended tenant, gets `401`, the same as
  an invalid key today.
- `ECOM_ALLOWED_ROUTES` stays global: route policy is the same for every
  tenant, and an ecom key is still default-deny.
- Every existing per-request check is unchanged and now runs inside the
  tenant's tables: `X-Order-Token`, `order_access_allowed()`,
  `X-Pay-Link-Token`, and scope rules.

## How records are kept apart

**Each tenant has its own set of DynamoDB tables.** Every database call
works out the table name at call time from the request's tenant:

```
table = TABLE_PREFIX (environment) + tenant.table_prefix + base_table_name
```

| Tenant / environment | Orders table | Clients table |
|---|---|---|
| Acme, prod (`TABLE_PREFIX=nh_`) | `nh_acme_Orders` | `nh_acme_Clients` |
| Acme, test (`TABLE_PREFIX=nh_test_`) | `nh_test_acme_Orders` | `nh_test_acme_Clients` |
| Platform tables, prod / test | `nh_Tenants` / `nh_test_Tenants` | — |

**Every table starts with `nh_` (prod) or `nh_test_` (test)** (owner rule,
2026-12-07, enforced at startup in production). Every tenant needs a valid,
non-empty prefix ending in `_` (`test_` is reserved). Sweet Vanilla's
unprefixed tables are therefore unreachable from this backend; its migration
copies its data into `nh_` tables (Phase 10 record, 10.3).

What this guarantees:

- **An Acme request physically reads and writes only `acme_*` tables.**
  No other tenant's tables are ever touched.
- **A cross-tenant ID lookup returns `404`.** If an Acme key asks for
  another tenant's `order_id`, the lookup runs against `acme_Orders` and
  finds nothing.
- **Isolation doesn't depend on query filters.** A record belongs to a
  tenant because of the table it lives in, so a new endpoint, scan or GSI
  query is isolated automatically.
- **A second, independent barrier: `tenant_id` on every record** (owner
  decision, 2026-12-07).
  - `BaseModel` stamps `tenant_id` from the tenant context on every write,
    never from the request body.
  - Every `BaseDAO` read path raises `TenantMismatchError` (logged as
    critical) for a record whose `tenant_id` differs from the request's
    tenant.
  - So a bug in table resolution still can't return another tenant's data:
    it fails loudly instead.
  - Records without a `tenant_id` are allowed only for a tenant flagged
    `allow_untagged_records` (Sweet Vanilla until its backfill, roadmap
    Phase 10).
  - **Implemented 2026-12-07** (roadmap Phase 1) in
    `src/services/dynamodb_service.py`.
- **Fail-closed.** If code reaches the database with no tenant resolved
  (for example a script, a background task with lost context, or a code
  path that skipped auth), `get_current_tenant()` raises an error. Nothing
  falls back to a default table.

## Design

### 1. Tenant context: `src/utils/tenant_context.py` (new)

- A `ContextVar` holding the current `Tenant`, plus `set_current_tenant()`
  and `get_current_tenant()`. The getter **raises** if nothing is set.
- `asyncio` tasks copy contextvars when they're created, so fire-and-forget
  email sends (`notification_management.py`, `payment_logic.py`) inherit
  the request's tenant. This must be verified for every background send
  during implementation.

### 2. Tenant registry (platform tables, new)

Platform tables get only the **environment** prefix (`TABLE_PREFIX`), never
a tenant prefix. They're marked `tenant_scoped = False`.

**`Tenants`**, keyed by `tenant_id` (`src/models/tenant.py`):

| Field | Example | Notes |
|---|---|---|
| `tenant_id` | `sweet-vanilla`, `acme` | Stable identifier |
| `name` | `Sweet Vanilla` | |
| `status` | `active` / `suspended` | A suspended tenant's keys are rejected |
| `table_prefix` | `acme_` (required; `test_` reserved) | Immutable after provisioning |
| `settings` | map | Business settings that move out of `config` (see section 4) |
| `created_at`, `updated_at` | | |

**`TenantApiKeys`**, keyed by `key_hash` (`src/models/tenant_api_key.py`):

| Field | Notes |
|---|---|
| `key_hash` | SHA-256 of the key. The plaintext is never stored, the same approach as `Order.access_token_hash`. |
| `tenant_id` | Owning tenant |
| `scope` | `admin` or `ecom` |
| `status` | `active` / `revoked` |
| `label`, `created_at` | Several keys per tenant/scope are allowed, so keys can be rotated without downtime. |

DAOs `TenantDAO` and `TenantApiKeyDAO` set `cacheable = True` to use the
existing in-memory TTL cache (`src/services/cache`), so resolving a tenant
doesn't cost a DynamoDB read on every request. Revoking a key takes effect
within the cache TTL.

### 3. Per-request table resolution

- In each model, rename `table_name` to `base_table_name`.
- Add `BaseModel.get_table_name()`, which returns
  `f"{config['TABLE_PREFIX']}{tenant.table_prefix}{cls.base_table_name}"`.
  Platform models skip the tenant part.
- Remove the import-time prefixing in `__init_subclass__`.
- Replace all ~25 `.table_name` reads with `get_table_name()`. This is a
  mechanical change.
- `get_table()`'s `_table_cache` and BaseDAO's `_cache_ns` are keyed by the
  full table name, so the cached boto3 Table objects and the DAO TTL cache
  become tenant-safe with no further change.
- `generate_object_id()` builds the ID prefix from `base_table_name`, not
  the tenant prefix, so IDs don't reveal which tenant owns them. Existing
  IDs are unaffected; IDs only need to be unique within their own table.

### 4. Tenant settings instead of global config

- *(As built: typed `TenantSettings` classes read with `current_settings()`; see the Phase 2 record, 2.D10.)* New `get_setting(key)` (`src/config/tenant_settings.py`) reads from
  `get_current_tenant().settings`. Platform-wide keys stay in the global
  `config` and are read as today: AWS credentials and region, pagination,
  `MAX_*_TTL_SECONDS`, `ECOM_ALLOWED_ROUTES`, `TABLE_PREFIX`.
- Every tenant-specific read in the table above moves to `get_setting()`.
- **Email templates** get a `branding` dict (store name, logo URL, colours,
  contact email, footer address) from tenant settings, replacing the
  hardcoded Sweet Vanilla values.
- **Order and invoice numbers** use the tenant's `order_number_prefix`
  (`SV-…`, `AC-…`). Uniqueness is still checked against the tenant's own
  `OrderNumberIndex` / `InvoiceNumberIndex`.

### 5. Token secrets

- Keep one master `PAY_LINK_TOKEN_SECRET` and one master
  `ORDER_LINK_TOKEN_SECRET` in env, both still required with no default.
- Each tenant's signing key is derived as `HMAC-SHA256(master, tenant_id)`,
  so **a pay-link or order-view token minted for one tenant never verifies
  under another**, even if IDs happen to collide. No per-tenant secret
  storage is needed.
- **Sweet Vanilla compatibility (migration phase only):** a tenant flag
  `legacy_token_secret: true` makes that tenant sign with the raw master
  secret instead of a derived key. Set on Sweet Vanilla at migration, with the
  master secrets set to the same values as `sw-db-lambda`'s, so pay-links and
  order-view links already in customers' inboxes keep working. No other
  tenant may have the flag.

### 6. Authentication changes (`quart_app.py`)

- `check_api_key()` resolves the key through `TenantApiKeys`, then
  `Tenants`, as shown in the request flow above.
- **No legacy-key fallback.** This is a fresh repo with no existing callers:
  every key comes from `TenantApiKeys` from day one. The seeded
  `X_API_KEY_ADMIN` / `X_API_KEY_ECOM` env keys are removed in Phase 1.
- New platform key `X_API_KEY_PLATFORM` (env, no default) for
  platform-level operations. **A tenant's admin key can never create, list
  or see other tenants.**

### 7. Provisioning a tenant (script, run by us)

```bash
python scripts/provision_tenant.py --env-file .env.test \
  --tenant-id acme --name "Acme Bakery" --prefix acme_ --settings acme.json
```

The script:

1. Upserts the `Tenants` row with its settings.
2. Creates all the tenant's tables by reusing `setup_all_tables()`
   (`src/business_logic/db_setup.py`) with the tenant context set. This includes
   `PaymentClaims`, which must exist before the tenant takes any gateway
   payment.
3. Generates one admin key and one ecom key, prints them **once**, and
   stores only their hashes.

Related changes:

- `POST /api/setup-db` runs against the calling tenant's tables.
- Existing scripts (`backfill_sort_order.py`, `backfill_payment_claims.py`)
  get a `--tenant` flag.

### 8. Downstream consumers

- No change to request or response shapes. The tenant is implied by the
  key, so `API_CONTRACT.md` only gets a revision row and an authentication
  note.
- Each tenant's storefront (a `nahoana-core-front` shop) is configured with
  that tenant's ecom key. Its `backend-swdb` adapter works unchanged, which is
  why the compatibility rule in `CLAUDE.md` matters. There's no multi-tenant
  admin console yet; until there is, tenant admin work uses the tenant's admin
  key directly.
- **One shared admin console for all tenants** (owner decision,
  2026-12-07).
  - Staff log in to a tenant through the console's platform-level console
    key, and the backend returns a signed, tenant-scoped staff session.
  - Every later console call is resolved to its tenant from that session,
    and roles are enforced by the backend.
  - Tenant admin keys stay for scripts and integrations only.
  - Full design: roadmap Phase 4.
- Email links use the tenant's `admin_url` and `shop_url`.

## Risks and open items

| Risk | Mitigation |
|---|---|
| A code path reaches DynamoDB outside a request (script, cron, background task that lost its context) | `get_current_tenant()` raises, so it fails closed. Scripts take `--tenant`. Background sends are checked in Phase 1. |
| Sweet Vanilla's live pay-links and order links stop verifying at migration | `legacy_token_secret` on the Sweet Vanilla tenant, with the same master secrets (section 5). |
| IAM: the new Lambda's role must reach each tenant's tables | Grant `table/<prefix>*` per tenant (and `Tenants`, `TenantApiKeys`). Grant Sweet Vanilla's tables only at migration. Done in AWS, outside this repo. |
| **Open: same AWS account as Sweet Vanilla, or a separate one?** | Same account: new tenants share the account's DynamoDB limits and the IAM policy must never grant Sweet Vanilla's unprefixed tables before migration. Separate account: clean isolation, but migration then means copying Sweet Vanilla's data across accounts. Owner to decide before Phase 3. |
| `TABLE_PREFIX` changes meaning (now environment prefix only) | Document it in CLAUDE.md. |
| Fixes landing in `sw-db-lambda` after the fork | Log them in `PORTING.md` and port them deliberately. |
| Hot-path latency from tenant lookup | Both DAOs are cached. A cold container makes one `GetItem` per table. |
| Per-tenant DynamoDB cost and limits (about 15 tables per tenant) | Fine at 2–10 tenants. Revisit the pool model if the count grows past that range. |
| A tenant suspended or a key revoked while the cache is warm | Takes effect within the cache TTL. Keep the TTL short (e.g. 60 s). |

## Rollout

See [MULTI_TENANCY_ROADMAP.md](MULTI_TENANCY_ROADMAP.md) for all phases
(0–10), their exit criteria and the go-live gate. This doc's sections map to
roadmap phases as follows:

| Section | Phase |
|---|---|
| Tenant context, registry, per-request tables, authentication, record `tenant_id` | 1 |
| Tenant settings, token secrets, branding | 2 |
| Provisioning | 3 |
| Shared admin console | 4 |
| Sweet Vanilla migration | 10 |

## Acceptance criteria

`tests/test_tenant_isolation.py` runs against local DynamoDB
(docker-compose), in the same style as `tests/test_payment_integrity.py`.

1. Provision tenants **A** and **B**. Each gets its own `*_`-prefixed
   tables.
2. Create a client, order, invoice and payment with A's admin key.
   - `GET /api/orders/id/<A order>` with **B's** key returns `404`.
   - `GET /api/clients/id/<A client>` with B's key returns `404`.
3. Every `/list` endpoint called with B's key returns none of A's records,
   and analytics (`/api/stats/...`) with B's key excludes A's data.
4. A pay-link or order-view token minted under A is rejected (`403`) on a
   request made with B's ecom key.
5. A request with an unknown, revoked or suspended-tenant key returns
   `401`.
6. A DAO call with no tenant context raises an error and touches no table.
7. Regression within one tenant: order create, payment, pay-link,
   order-view link and confirmation/update emails behave as in
   `sw-db-lambda`, and the seeded tests (`tests/test_payment_integrity.py`,
   `tests/test_preorder_client_identity.py`) still pass.
8. Order and invoice numbers carry each tenant's prefix.
9. Provisioning refuses an invalid or reserved `table_prefix` (empty, not
   ending in `_`, `test_`) and refuses to set `legacy_token_secret`
   (reserved for Sweet Vanilla's migration). In production the Lambda won't
   start unless `TABLE_PREFIX` is `nh_` or `nh_test_`.
10. A record carrying tenant A's `tenant_id`, planted in tenant B's table,
    raises `TenantMismatchError` when read with B's key, and a `tenant_id`
    sent in a request body is ignored.
