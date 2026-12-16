# Phase 1: Tenant foundation

| | |
|---|---|
| Status | **Done** 2026-12-07 (committed `9f6ecf7`, not deployed) |
| Scope | [Roadmap, Phase 1](../MULTI_TENANCY_ROADMAP.md#phase-1-tenant-foundation-done-2026-12-07) |
| Previous / next | [Phase 0](PHASE_00_SEED.md) / [Phase 2](PHASE_02_SETTINGS_AND_BRANDING.md) |

## Questions and answers

| # | Date | Question | Answer (owner) |
|---|---|---|---|
| 1.1 | 2026-12-07 | Should every record carry a `tenant_id`, checked on every read, in addition to tables per tenant? | **Yes: separate tables plus the `tenant_id` check** (two independent barriers). |
| 1.2 | 2026-12-07 | (Raised by the owner, looking at `src/models/client.py`) Why is there no tenant on the `Client` model? | No code existed yet at that point. By design the table is the boundary; question 1.1 then added `tenant_id` as a second barrier. It lives in the storage layer, not on the models (see Resolution). |
| 1.3 | 2026-12-07 | Start with Phase 1, or set up AWS and deploy the seed first? | **Start Phase 1.** |
| 1.4 | 2026-12-07 | Copy `API_CONTRACT.md` v7.0 to `nahoana-core-front` now? | **Not yet.** Set everything up first; copy the contract once the backend is set up. |
| 1.5 | 2026-12-07 | (Owner statement) Every model now has a tenant prefix; all queries, searches and fetches for any tenant should go through it. | **Confirmed, already the case.** Every DynamoDB access (get, scan, GSI query, batch_get, conditional and transactional writes, cache keys, table setup) resolves its table through `BaseModel.get_table_name()` / `resolve_table_name()`, which applies `TABLE_PREFIX` + the request's tenant prefix. A grep on 2026-12-07 found no hard-coded or unprefixed table name in `src/`, `scripts/` or `quart_app.py`. Fetching *across* tenants from one call isn't possible by design; platform tooling does it one tenant at a time with `tenant_scope()` (scripts: `--tenant`), and a platform API for it belongs to [Phase 7](PHASE_07_TENANT_LIFECYCLE.md). |
| 1.6 | 2026-12-07 | (Owner, looking at `src/models/category.py`) Make `tenant_id` visible on the models instead of an implicit allocation in the storage layer. | **Done** (1.D12). Every tenant table model now declares `self.tenant_id` and returns it from `to_dict()`; it appears in API responses. |

## Decisions made while building

| # | Decision | Why |
|---|---|---|
| 1.D1 | The `tenant_id` stamp and check live in `src/services/dynamodb_service.py`, not in each model's `to_dict()`. | It's the one layer every read and write passes through. Most models hand-write `to_dict()`, so a model-level stamp would be easy to miss. |
| 1.D2 | *Superseded by 1.D12.* `tenant_id` is **stripped** on read. | Models and API responses never carry it, so the payload shapes stay compatible with `sw-db-lambda`, and a `tenant_id` sent in a request body can't reach storage. |
| 1.D3 | **Superseded by Phase 3 3.D5** (`allow_untagged_records` removed; untagged records are always refused). Was: untagged records are governed by a new tenant flag, `allow_untagged_records`, not by `legacy_token_secret` as the roadmap first said. | Trusting untagged data and signing links with the old secret are separate concerns for Sweet Vanilla's migration and should be switched independently. |
| 1.D4 | `BaseModel.table_name` was **removed**, not kept as an alias. | Any reader still using it fails loudly instead of addressing an unprefixed table, which in this AWS account would be Sweet Vanilla's. |
| 1.D5 | A record from another tenant makes the request fail with `500`, not `404`. | It means barrier 1 failed, so it's an alarm condition, not a normal "not found". It is logged as critical. |
| 1.D6 | `BaseDAO` re-raises `TenantContextError` / `TenantMismatchError` unwrapped. | It previously wrapped every error in a plain `Exception`, which hid tenant-barrier failures. Found by the isolation tests. |
| 1.D7 | Generated IDs use `base_table_name` (`clients_ab12cd`). | An ID never reveals its tenant or environment. Before this, `TABLE_PREFIX=test_` produced IDs like `test_clients_…`. |
| 1.D8 | The isolation tests run on **moto** (in-process DynamoDB), added in `requirements-dev.txt`. | Docker isn't installed on the development machine. moto keeps the tests offline with no AWS needed. It's never shipped in the Lambda package. |
| 1.D9 | Platform tables are created by a separate `POST /api/platform/setup-db` (platform key). `POST /api/setup-db` is tenant-admin only and creates that tenant's tables. **Second half superseded by Phase 3 3.D5:** the tenant route is removed and `/api/platform/setup-db` creates all tables (platform and shared) once per environment. | Platform operations need a platform credential, never a tenant one. |
| 1.D10 | Scripts take a required `--tenant` (`scripts/lib/tenant_cli.py`). | There's no default tenant; a script must name the tables it touches. |
| 1.D11 | One commit covering Phases 0 and 1 (`9f6ecf7`, pushed 2026-12-07). | Phase 0 was never committed on its own. The pristine seed can be reproduced from `sw-db-lambda`'s commit `e180593`. |
| 1.D12 | `tenant_id` is a **visible attribute on every tenant table model** (answer 1.6): set in `__init__` from the tenant context via `BaseModel.current_tenant_id()`, returned by `to_dict()` and so in API responses, never read by `from_dict()`, and set-once (`BaseModel.__setattr__` ignores changes). The storage layer still enforces it: it no longer strips the field on read, and a write whose item names another tenant raises `TenantMismatchError`. | Explicit beats implicit. A reader of `category.py` sees which tenant owns the record. Set-once matters because ~20 handler sites copy request-body keys onto models with `setattr()`; without it a body `{"tenant_id": "b"}` would re-home the record (the write check would then fail it with a 500). Additive to the API (contract v7.1), so `sw-db-lambda` consumers aren't broken. Embedded sub-objects (`Address`, `ItemOption`, `OrderItem`, …) are not records and don't carry it. |
| 1.D13 | Owner request (2026-12-07): the DAO must have the tenant and fail loudly without it. Every public `BaseDAO` method starts with `require_tenant_id()`, raising the new `TenantNotSetError` (a `TenantContextError`) naming the DAO; subclass methods that reach DynamoDB directly call it too. Writes also refuse a model built for another tenant (`_check_owner`). `dynamodb_service.delete_item` is now conditional (`attribute_not_exists(pk) OR tenant_id = :current`): a hard delete never removes another tenant's record. `TenantDAO` and `TenantApiKeyDAO` split into `tenant_dao.py` / `tenant_api_key_dao.py`. Each DAO declares `requires_tenant = True/False` in its own class body (enforced against `model_cls.tenant_scoped` by `BaseDAO.__init_subclass__`), and every public method a tenant DAO defines calls `require_tenant_id()` in its own body (owner follow-up: it must be visible in each DAO, e.g. `ClientCreditDAO`, `ClientDAO`). Removed `BaseModel.delete_item` (unchecked delete path, unused), `BaseDAO.search_table` (empty stub) and `BaseDAO.all` (unused). | The tenant is **not** a method argument: it comes only from the authenticated request (or `tenant_scope()`), so a handler can't hand the DAO a tenant id taken from a payload. Failing at the DAO boundary gives a clear error before any table is resolved. Deletes had no barrier-2 check before. Tests: `tests/test_typed_models_and_dao.py` (`check_dao_requires_tenant` covers all 13 tenant DAOs × 15 methods plus subclass methods; `check_write_of_foreign_model_refused`; `check_delete_barrier`). |
| 1.D14 | Owner question on caching in a multi-tenant environment (2026-12-07). The read cache was already tenant-separate (keys use the tenant's physical table name). Added: (1) a `tenant_id` re-check on every cache hit (`BaseDAO._cache_get`), so a hit is guarded by both barriers like a DynamoDB read; (2) bounds: LRU eviction with `CACHE_MAX_ENTRIES` (5000) overall and `CACHE_MAX_ENTRIES_PER_OWNER` (1000) per tenant, expired entries removed on read / when space is needed (before, nothing was ever removed); (3) deep copies on set and get, so an unsaved change to a returned model can't leak to the next request. TTL stays 60 s (`CACHE_TTL_SECONDS`). | Before: unbounded growth (tenants × records per container) with one tenant able to exhaust a container's memory; a hit skipped the record-level check; returned objects were shared. Staleness across containers is bounded by the TTL and accepted for now (follow-up below). Tests: `check_cache_behaviour` and `check_cache_isolation`. |

## Resolution

- **New files:**
  - `src/utils/tenant_context.py`: a ContextVar, `get_current_tenant()`
    (raises when none is set) and `tenant_scope()`
  - `scripts/lib/tenant_cli.py`
  - `src/models/tenant.py` and `src/models/tenant_api_key.py` (platform
    tables, `tenant_scoped = False`)
  - `src/dao/tenant_dao.py`: `TenantDAO`, plus `TenantApiKeyDAO` with
    `issue()` and `find_active()`; both cached
- **Authentication** (`check_api_key()` in `quart_app.py`):
  - SHA-256 of the key → `TenantApiKeys` → `Tenants`; both must be active,
    otherwise `401`
  - sets `g.api_scope`, `g.tenant` and the tenant context
  - the context is cleared at the start and teardown of every request
  - the platform key (`X_API_KEY_PLATFORM`) reaches only `/api/platform/*`
  - `X_API_KEY_ADMIN` / `X_API_KEY_ECOM` removed
- **Barrier 1** (as built in Phase 1; replaced by shared tables with `tenant_id`
  in every key in Phase 3, 3.D5): `BaseModel.get_table_name()` builds
  `TABLE_PREFIX + tenant.table_prefix + base_table_name` per request. All
  ~25 readers were moved over. Both caches (the DAO TTL cache and the boto3
  Table cache) are keyed by the resolved name.
- **Barrier 2:** `tenant_id` is stamped on `put_item`, `put_item_if_absent`
  and `transact_put`, and checked by `check_tenant_items()` on every read
  path. That includes `BaseDAO.batch_get` and `PaymentClaimDAO`'s raw read.
- **Docs:** `CLAUDE.md` (new "Multi-tenancy" section; auth, config, DB setup
  and removed-code sections), `API_CONTRACT.md` v7.0, the roadmap, the design
  doc.

## Verification

All pass, run 2026-12-07:

| Suite | Checks |
|---|---|
| `tests/test_tenant_isolation.py` (new) | `check_auth` (no, unknown or revoked key and suspended tenant → 401) · `check_scopes` (ecom allowlist, platform key isolation) · `check_cross_tenant` (B gets 404 or a list without A's record; body `tenant_id` ignored; record physically in A's table, stamped `a`; no `tenant_id` in responses; IDs unprefixed) · `check_record_barrier` (A's record planted in B's table refused by get, scan, batch_get, find and list_page; API returns 500; untagged record refused unless `allow_untagged_records`) · `check_no_context` · `check_cache_isolation` |
| `tests/test_payment_integrity.py` | 7 checks, now run inside a test tenant, plus an assertion that both items of a transactional write are stamped |
| `tests/test_preorder_client_identity.py` | 4 checks, unchanged |

## Open questions

None blocking.

## Follow-ups

- Copy `API_CONTRACT.md` to `nahoana-core-front`: **deferred by the owner
  (1.4) until setup is complete**. The owner does the copy, per that repo's
  working agreement.
- Tenants and keys are created by hand (`TenantDAO`,
  `TenantApiKeyDAO.issue()`) until `provision_tenant.py` arrives in
  [Phase 3](PHASE_03_PROVISIONING_AND_TEST_ENV.md).
- Nothing is deployed. See Phase 3 for the AWS setup.
- Cache invalidation is per container (1.D14): a suspension, key revocation or settings change reaches every warm container within `CACHE_TTL_SECONDS` (60 s), not instantly. If that's too slow for suspensions/revocations, [Phase 7](PHASE_07_TENANT_LIFECYCLE.md)'s platform API can bypass the cache for those reads or broadcast an invalidation.
