# BaseHandler: writing a handler (as built, 2026-12-12)

`src/core/base_handler.py`. A handler is a class that **declares what is specific to its resource**; everything
standard comes from `BaseHandler` and the model. Categories went from 340 lines (hand-written routes, schemas,
bulk code, cache and error handling) to **113**, most of them comments and the five rules below.
Worked example: `src/handlers/crud/category_management.py`. Detail per feature: `CATEGORY_BASE_HANDLER.md`.
The original design draft (`BASE_HANDLER_SPEC.md`) is the "why"; this file is the "what exists".

## The smallest handler

```python
class MarketHandler(BaseHandler):
    blueprint_name = "market_management"       # the key in src/config/route_manifest.json
    model = Market                             # annotate its __init__ (name: str = None) so types are known
    dao = MarketDAO

market_management = MarketHandler()            # an NhBlueprint: RouteRegistry finds and mounts it
```

That serves list, get, find, create, update, delete with derived schemas, validation, roles, paging, `?q`,
`?sort`, `ETag`/`If-Match`, cache and error answers. Add only what differs:

| You write | When |
|---|---|
| `field_rules = {"name": Str(required=True, max_length=120)}` | limits, enums, features: replaces one derived input field |
| `bulk_update_rules = {...}` | a field behaves differently in bulk-update only |
| `readonly` / `hidden` / `show` | fields never accepted / never shown / secret-looking names to show anyway |
| `searchable`, `filters`, `sortable`, `default_sort` | what `?q`, `?<field>=`, `?sort=` accept |
| `lookups = {"name": Lookup(index="NameIndex", unique=True)}` | `GET /<field>/<value>` for more fields; `aliases` for legacy URLs |
| `Alias("/lookup", {"field": "code"})` (override `_find_aliases`) | A legacy URL that took the value from the query string: an alias that fixes the field but not the value reads it from `?<field>=` (400 when missing). `check_found(record)` is called with the one record a unique lookup found: raise `Gone` etc. to refuse it (the discount handler's `/lookup` answers 410 for an inactive discount) |
| `exposes = (...)` | the verbs served; `purge` and the four `bulk_*` are opt-in; `upsert_key` for `bulk_upsert` |
| `ecom_verbs = ("list",)` | verbs the storefront key may call |
| `paths = {...}` | a different URL or HTTP methods for a verb |
| `build` / `apply` / `mark_deleted` / `before_purge` | hooks for the one rule that isn't standard |
| `list_records`, `create_record`, ... | replace a whole verb |
| `@endpoint("/x", methods=[...])` | an extra route |
| `declare create_schema = ...` | a shape that cannot be derived; wins over derivation |

## What the base class does for you (and a handler used to do)

| Concern | Now |
|---|---|
| **Routes** | One vocabulary: `list get find create update delete purge bulk_create bulk_update bulk_upsert bulk_delete`, operation id `<resource>.<verb>`. `get` (`/id/<v>`) and `list` (`/list`) are *aliases* of `find` (`/<field>/<value>`): `NhBlueprint.route(..., aliases=[Alias])`. |
| **HTTP methods** | A verb's `paths` entry may be a tuple of methods: `update`, `bulk_update`, `bulk_upsert` take **PUT and POST** by default (callers that can't send PUT/PATCH). Reads and deletes keep one. |
| **Schemas** | Derived from the model (`src/core/model_helpers/model_schema.py`): input, patch (+ key echo), output (hides `tenant_id`, secret-looking names). Unknown body fields are `400 VALIDATION_FAILED` with per-field `errors[]`. |
| **Reads** | Cheapest place first: the tenant's cached list, the key, the field's GSI, then a scan (`find_by`). Scalar or list fields (`?exact=true`). `ListQuery` does `q`, filters, sort, offset cursor. |
| **Cache** | Manifest `cacheable` routes use the tenant's cached list only while the tenant has an active staff session; writes keep it current (`BaseDAO._after_write`); optional cross-container `CACHE_VERSION_STAMP`. `X-Cache` header. |
| **Writes** | `create` 201; `update` partial; `delete` soft (`status="deleted"`); `purge` hard, ADMIN, audited in one transaction, `before_purge` can refuse (409). The manifest's `deletes` says which is soft or hard; startup fails on disagreement. |
| **Bulk** | One object or an array, partial success with `errors[]`, `BULK_MAX_ENTRIES`, every entry parsed before any write, one cache-stamp bump per request, the schema a parameter (`bulk_create_records(entries, schema=...)`). |
| **Concurrency** | `ETag` = `updated_at`; `If-Match` makes update one conditional write (`412 VERSION_CONFLICT` with the current version); `require_if_match` makes it mandatory (`428`). |
| **Errors** | `NhBaseException` subclasses raised anywhere become the standard envelope (`install_error_mapper`); no per-handler try/except. |
| **Roles, versions, storefront** | Declared on each route, published to `RouteRegistry`; manifest lifecycle (`since`, `until`, `Deprecation`/`Sunset`, `410`), `GET /api/versions`. |
| **Declaration checks** | A wrong declaration (unknown lookup field, missing index, bad `paths`, bulk verb to the storefront, rule for a missing field) stops the class at import, not a request. |

## Rules that stay in the handler file

Anything about the business: category's `sort_order` append-to-end default, the purge guard against items, the
status route. Business logic with many steps goes to `src/business_logic/` as before; the handler only shapes the
request and answer. Tenant isolation is the DAO's.

## Porting a handler (checklist)

Full walkthrough: [HOWTO_CREATE_HANDLER.md](../HOWTO/HOWTO_CREATE_HANDLER.md).

1. Annotate the model's `__init__` (`str`, `int`, `bool`, `Decimal`); a parameter with no default is required on create.
2. Write the class with `blueprint_name`, `model`, `dao`, `field_rules`, `lookups`, `exposes`.
3. Move the blueprint from `unmounted` to `blueprints` in `src/config/route_manifest.json`; add `cacheable` and `deletes` entries.
4. Update `src/config/route_roles.py` (new routes, POST twins) and delete the old module's routes.
5. Run `tests/test_route_roles.py`, the handler's tests, then the full suite; note behavior changes in `API_CONTRACT.md`.

## Tests

`test_base_handler`, `test_lookup`, `test_model_schema`, `test_nh_blueprint`, `test_category_handler`,
`test_bulk_and_concurrency` (all offline, moto). Against the deployed test function: `tests/live_category_check.py`.
