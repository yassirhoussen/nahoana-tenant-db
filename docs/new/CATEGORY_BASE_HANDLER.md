# Categories on BaseHandler, and cacheable routes

**Status:** built 2026-12-12, offline-tested (`tests/test_category_handler.py`), not deployed. Request: port
`category_management` onto `BaseHandler` as the first real handler, serve only it (plus the auth/tenant
handlers) for now, and mark its routes `cacheable` in the manifest "as long as the tenant has 1 active
session". Related: [`BASE_HANDLER_SPEC.md`](BASE_HANDLER_SPEC.md), [`API_VERSIONING.md`](API_VERSIONING.md).

## What is mounted

`src/config/route_manifest.json` mounts `category_management`, `user_management`, `tenant_management`,
`audit_management` and `platform_audit` (staff login, tenant resolution and the audit log are needed to call
anything). The thirteen business handlers (clients, orders, order tracking, items, discounts, payments,
invoices, preorders, stats, markets, delivery, notifications, pay-link) are listed under `unmounted`: their
code is untouched, their routes answer `404`. Porting one back = move its entry from `unmounted` to
`blueprints`. `ROUTE_MANIFEST_PATH` (env var) points the app at another manifest file; the legacy test suites
use `tests/route_manifest_full.json` (everything mounted) so they keep covering the unported handlers.

## The handler

`src/handlers/crud/category_management.py`: `CategoryHandler(BaseHandler)` with `CategoryIn` / `CategoryPatch` /
`CategoryOut` schemas, `searchable = (name, description)`, `filters = (status,)`, `sortable = (sort_order, name,
status)`, `lookups = {"name": Lookup(index="NameIndex", unique=True)}`, `ecom_verbs = ("list",)`.

### One vocabulary for the standard routes (every `BaseHandler`)

| Verb | Route | Role | Notes |
|---|---|---|---|
| `list` | `GET /list` | VIEWER | search `?q`, filter, `?sort`/`?order`, paging |
| `create` | `POST /create` | MANAGER | `201` |
| `update` | `PUT /update/<id>` | MANAGER | partial: send only what changes (was called `patch` internally) |
| `delete` | `DELETE /delete/<id>` | MANAGER | **soft**: the record stays, `status` becomes `deleted` |
| `purge` | `DELETE /purge/<id>` | ADMIN | **hard**: the record is removed; opt-in (`exposes`); audited (`record_purged`) in the same transaction; `before_purge()` can refuse with a `409` (categories: refused while they still have items) |
| `find` | `GET /<field>/<value>` | VIEWER | the one read-one/read-some route: the key and every field in `lookups`; any other field is `404` |
| `get` | `GET /id/<value>` | VIEWER | an **alias** of `find` with the field fixed to the key (own operation id `categories.get`) |

Operation ids are `<resource>.<verb>` (`categories.update`). Extra routes are `@endpoint`s: `list/status/<s>`,
`list/category/<id>` (still served by the item module) and `update/<id>/status/<s>`. The bulk routes are standard verbs (below).

The manifest says which DELETE is soft and which hard, and **startup fails if it disagrees with the code**:

```json
"deletes": {"DELETE /api/categories/delete/<category_id>": "soft", "DELETE /api/categories/bulk-delete": "soft", "DELETE /api/categories/purge/<category_id>": "hard"}
```

### Aliases (`NhBlueprint.route(..., aliases=[Alias(rule, defaults, ecom, operation)])`)

An alias is another URL for the same view with some arguments fixed (`Alias("/name/<value>", {"field": "name"})`).
It is registered as its own route (the role tables and the storefront allow-list are keyed by route), inherits
the canonical route's role, version, storefront access and operation id unless it sets its own, and is published
with `alias_of` naming the canonical route. A route declared twice (same method and URL, by hand or through an
alias) is refused when the class is built. `BaseHandler` declares them for you: `/id/<value>` for the key and
`/<field>/<value>` for each `lookups` field. A `cacheable` entry on the canonical route covers all its aliases;
`ecom_verbs` can open one alias without the others (`"get"` = the `/id/` alias, `"find"` = the rest).

### `GET /<field>/<value>` (lookups)

A handler declares which fields can be looked up (`lookups = {field: Lookup(index=..., unique=...)}`); the field
must be shown by the response schema (a lookup would otherwise reveal it) and a real field of the model, and an
`index` must be a GSI the model defines. `GET /name/Macarons` replaces the old `/name/<category_name>` route
(same URL, same answer: one record, `404` when none). A non-unique field answers a page of records, with the
list's own options (`limit`, `cursor`, `sort`, `order`, `q`, filters).

Matching (`src/core/api/lookup.py`): a scalar field is equal as text; a list field matches when it holds the value
(`/notes/red`) or all of several comma-separated values (`/notes/red,blue`); `?exact=true` asks for exactly that
set. A missing field never matches.

### Reads look in the cheapest place first (reads cost money)

`BaseHandler.find_by` / `records`: 1. the tenant's cached list, when the manifest marks the route cacheable and the
tenant has a live staff session (a miss in a complete cached list is a real miss: no DB call); 2. the record's own
key (the per-record cache, then one GetItem); 3. the field's GSI (a Query, never a Scan); 4. a scan (cached when
allowed). Cacheable routes answer with `X-Cache: hit | miss | bypass`.

### What a caller sees that is different

- A body field the API doesn't know is refused: `400`, `error_code: VALIDATION_FAILED`, `data.errors[] =
  {field, code, message}` (all errors at once). Before, any key was set on the record.
- `POST /create` answers `201` (was `200`). `name` is required and not blank; `status` must be a
  `CategoryStatus`; `sort_order` a whole number >= 0 (a digit string is accepted).
- Records no longer include `tenant_id` (a response schema lists what leaves the API).
- `?sort=`, `?order=` work on the list; an unknown query parameter is a `400`.
- `/list/status/<status>` pages with the same offset cursor as `/list`.
- New: `DELETE /purge/<id>` (ADMIN), `GET /<field>/<value>` for declared fields, `X-Cache` on cacheable reads.
- Unchanged: the `sort_order` tenant feature, the storefront key may only list, VIEWER reads / MANAGER writes.

## Cacheable routes

The manifest has a top-level list of reads that may be served from the tenant's read cache (the key is the
route's real rule, so the generic lookup is `GET /api/categories/<field>/<value>`):

```json
"cacheable": ["GET /api/categories/list", "GET /api/categories/<field>/<value>", "GET /api/categories/list/status/<status>"]
```

**When it applies:** a cacheable route reads from the cache **only while the tenant has an active staff
session** (`ActiveSessions`). Otherwise it reads the table. What is cached: the tenant's whole-table scan (one
entry, `BaseDAO.scan_cached()`), for the TTL the tenant set for the table (`settings.cache.categories_ttl`,
default 60 s, `0` = off), and not at all above `CACHE_SCAN_MAX_RECORDS` records (default 2000).

**Writes keep it in step instead of dropping it** (`BaseDAO._after_write` / `_after_remove`, so scripts and any
other writer do it too): once a write has committed, the record's own entry is replaced by the record **as a read
would return it** (`dynamodb_service.read_back`), and the cached list, if there is one, has it replaced or added,
without extending the entry's expiry (`TTLCache.mutate`). A hard delete removes it from both. A create does not
build a list from one record. Soft delete = a status change: the record stays in the cached list, marked
deleted. If updating the cache fails for any reason the entries are dropped and the write still succeeds. The
tenant's last active session ending drops the cached list. Platform tables (tenants, API keys) keep drop-on-write.

"Active session" = `ActiveSessions` (`src/services/active_sessions.py`): counted from its first validated request,
until logout/revoke/`expires_at`. Per container, like every cache here: another container's writes are seen
only when the TTL ends. A GSI read (by-name with no cached list) is eventually consistent: a name created a
moment ago may not be found there yet; the cached list and the by-id path don't have that gap.

## Schemas are derived from the model (`src/core/model_helpers/model_schema.py`)

A handler declares **only where it differs**; `create_schema`, `update_schema`, `response_schema` (and
`bulk_update_schema` when `bulk_update_rules` exist) are built from the model's `__init__` unless the handler
declares them itself (a declared Schema class always wins). From the constructor's names, annotations and defaults:

| Schema | Derived as |
|---|---|
| create (`<Model>In`) | every parameter except the key, `tenant_id`, `created_at`, `updated_at` and the handler's `readonly`. Type from the annotation: `str` Str, `int` Int, `bool` Bool, `Decimal` Money, none/other Raw (unchecked). A parameter with **no default is required**. Unknown body fields are refused, as for every Schema. |
| update (`<Model>Patch`) | the same fields, all optional, plus the key (the console echoes it; the URL's id wins) |
| response (`<Model>Out`) | every parameter and public `@property` (e.g. `is_active`), except `tenant_id`, the handler's `hidden`, and secret-looking names (`password`, `secret`, `token`, `hash`) unless listed in `show`. Records are rendered by the model's `to_dict()`; the schema only picks the fields. |

So a model should **annotate its constructor** (`name: str = None`, `sort_order: int = None`): that is how the
types are known. Constraints, enums, features and anything unusual are stated per field:

```python
field_rules = {"name": Str(required=True, allow_blank=False, max_length=120),   # replaces the derived field
               "status": Enum(CategoryStatus),
               "sort_order": Int(min=0, coerce=True, feature="sort_order", when_disabled="ignore")}
bulk_update_rules = {"sort_order": Int(min=0, coerce=True, feature="sort_order", when_disabled="refuse")}  # bulk-update only
```

`field_rules` names must be derived input fields (the key, server-owned and unknown names stop the class at
definition). Categories went from four hand-written schema classes to this block. The delete verbs take no body
schema (`bulk_delete` takes ids). Needs a different shape entirely: declare `create_schema = ...` and the derivation
steps aside for that one.

## Alternative HTTP methods (`paths`)

Some languages, proxies and firewalls can't send `PUT` or `PATCH`. A verb's entry in `DEFAULT_PATHS` /
`paths` is `(method, path)` where `method` may be a **tuple**: the first is canonical, the others are extra
routes on the same URL and view (same role, validation, `If-Match`, answers, storefront access). Defaults:
`update`, `bulk_update` and `bulk_upsert` are `("PUT", "POST")`. A handler can change them, for example
`paths = {**BaseHandler.paths, "update": (("PATCH", "PUT", "POST"), "/update/<{id}>")}`. Each method is its own
published route (role tables, `GET /api/versions`), so `src/config/route_roles.py` lists the POST twins. Reads
(GET) and deletes (`delete`, `purge`, `bulk_delete`) keep a single method: the manifest's `deletes` is keyed by it.
Extra `@endpoint`s choose their own `methods` (categories' `update/<id>/status/<status>` takes PUT and POST).

## Bulk verbs

Opt-in through `exposes`, role MANAGER, never open to the storefront key. One object or an array in; **partial
success** out: an entry that fails is reported in `errors[]`, the others still go through (always `200`, `201` for
bulk-create). At most `BULK_MAX_ENTRIES` (default 200) entries per request, else `400 VALIDATION_FAILED`.

| Verb | Route | Entry | Answer `data` |
|---|---|---|---|
| `bulk_create` | `POST /bulk-create` | parsed with `bulk_create_schema` (default `create_schema`) | `created[]`, `errors[]`, `etags{id: etag}` |
| `bulk_update` | `PUT /bulk-update` | carries the key; optional `if_match`; `bulk_update_schema` (default `update_schema`; categories use `CategoryReorder`, which *refuses* `sort_order` when the tenant has the feature off) | `updated[]`, `errors[]`, `etags` |
| `bulk_upsert` | `PUT /bulk-upsert` | the record whose `upsert_key` (a unique lookup; categories: `name`) equals the entry's is updated, none means created | `created[]`, `updated[]`, `errors[]`, `etags` |
| `bulk_delete` | `DELETE /bulk-delete` | `{"ids": [...]}`, or an array of ids / objects with the key. **Soft** (manifest `deletes`) | `deleted[]`, `errors[]` |

**The schema is a parameter**: `bulk_create_records(entries, schema=None)`, `bulk_update_records(entries, schema=None)`,
`bulk_upsert_records(entries, create_schema=None, update_schema=None)`; omitted, the class's own is used, so a handler
can bulk-load with a different shape than a single create accepts. Each entry is **planned (parsed) before anything is
written**: an entry for a feature the tenant has off refuses the whole request, before any write. Per-entry errors:
`{"entry", "errors": [...]}` (validation), `{"entry", "error"}` (key missing), `{<key>: id, "error"}` (not found,
already deleted, version conflict: with `error_code` and `current_etag`). `begin_bulk()` resets per-batch state
(categories read the table once for the append-to-end `sort_order`, then count). A bulk request does **one** bump of
the version stamp, not one per entry (`BaseDAO.deferred_stamp()`).

## Concurrent edits: `ETag` / `If-Match`

A single-record answer (`get`/`find` by a unique field, create, update, delete) carries `ETag: "<updated_at>"`. A
list has none.

* `PUT /update/<id>` **with** `If-Match: <etag>` reads the record straight from the table (never the cache) and
  saves it with **one conditional write** (`BaseDAO.save_if_unchanged`: `updated_at = :expected`), so two editors
  who read the same version can't both win, even in two containers. A stale version is `412 VERSION_CONFLICT`, with
  `data.current_etag` and `data.current` (the record as it is now) so the console can show or merge it. `*` means
  "any version, but it must exist"; `W/"..."` and the unquoted form are accepted.
* **Without** the header an update is last-write-wins, as before. A handler can insist: `require_if_match = True`
  gives `428 IF_MATCH_REQUIRED` (single and bulk entries; the model must have `updated_at`).
* A bulk entry sends `if_match` in the body; a conflict is that entry's error, the rest go through.
* Not applied to: create, delete, purge (nothing to overwrite), and tables whose model has no `updated_at`.

## Version stamp (cross-container cache freshness), `CACHE_VERSION_STAMP`, default off

Caches are per container, so another container's write is otherwise seen only when the TTL ends. With the stamp
on, every committed write to a cached tenant table also adds 1 to `Tenant.data_versions[<table>]`
(`TenantDAO.bump_data_version`, one atomic `UpdateItem`: **one extra write per write**, one per bulk request). Staff
calls already read the tenant row fresh, so the check costs no read: before a cached read, if the table's counter
isn't the one this container loaded its entries at, **every cached record and list of that table is dropped**
(reloaded on demand). A container's own writes keep its cache valid (its counter moves by exactly one); a jump of
more means someone else wrote and the entries are dropped. A failed bump is logged and never fails the write (the
entries are dropped; other containers fall back to the TTL). Storefront-key reads use the tenant row cached for up
to the shared TTL, so for them the bound is unchanged. Trade: turn it on if staff in more than one container must
see each other's edits at once, off to save the extra write.

## Acceptance

`tests/test_category_handler.py` (15 checks), `tests/test_model_schema.py` (derivation, rules, handler integration), `tests/test_bulk_and_concurrency.py` (bulk verbs, `If-Match`/412/428, `save_if_unchanged`, the version stamp with two simulated containers), `tests/test_nh_blueprint.py` (aliases) and `tests/test_lookup.py` (9 checks: matcher, declarations, array
and scalar lookups, cache-first reads, write-through, DAO cache rules, `TTLCache.mutate`, the `deletes`
contract). The other suites run unchanged against the full test manifest.
