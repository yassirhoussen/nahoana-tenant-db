# HOWTO: create (or port) a handler on BaseHandler

Step by step, with the three finished handlers as worked examples:
`category_management.py` (richest: sort order, bulk, purge guard), `discount_management.py` (aliases, status
routes, cross-field rules), `market_management.py` (typed nested objects, async geocoding, computed reads).
Reference for every option: [BASE_HANDLER.md](../new/BASE_HANDLER.md). Order of work for the remaining handlers:
[../HANDLER_UPDATE_BACKLOG.md](../HANDLER_UPDATE_BACKLOG.md).

## What you get for free, and what you write

A handler class **declares only what is specific to its resource**. The base class supplies the routes, the schemas
(derived from the model), validation, paging, `?q` / `?sort` / filters, `ETag` / `If-Match`, the tenant cache, soft
delete / purge, bulk verbs, role checks, version lifecycle and the error envelope. Target size: 100-150 lines, most of
them field rules and the few business rules the base can't know.

## Step 0: decide before coding

| Question | Why it matters |
|---|---|
| Which verbs does the resource need? | `exposes`. `purge` and the four `bulk_*` are opt-in. Markets expose only `list get create update` (no delete). |
| Soft or hard delete? | The base `delete` is **soft** (`status = "deleted"`). A hard remove is `purge` (ADMIN, audited). |
| Which legacy URLs must keep working? | Each becomes an **alias** (or stays an `@endpoint`) and is listed in `API_CONTRACT.md`; a BFF may call it. |
| Which routes may the storefront (ecom key) reach? | `ecom_verbs`, and `ecom=True` on an alias/endpoint. Default-deny. |
| Which fields are looked up by value? | `lookups`: needs a GSI on the model for a fast unique lookup. |
| What does a missing or wrong field do today? | Note every behaviour change; they go in the doc and the contract revision row. |

## Step 1: the model

`src/models/<name>.py`. Annotate `__init__` so the schema can be derived:

```python
def __init__(self, name: str = None, status: str = "Active", cutoff_day: int = None, ...):
```

- `str`, `int`, `bool`, `Decimal`, or a typed sub-object; a parameter **with no default is required on create**.
- Nested structures are explicit classes with `to_dict()` / `from_dict()`, never dicts (typed models rule). Lists
  convert with `typed_list(cls, values)` (`src/core/model_helpers/model_fields.py`); fields set by handlers are properties whose
  setters convert dicts.
- Dates: use `parse_datetime` / `model_fields` helpers in `from_dict()`; numbers come out of DynamoDB as `Decimal`,
  coerce what the API promises as `int` (the discount `min_quantity` bug).
- Declare indexes in the model (`key_schema`, GSIs). Only a **one-attribute key** is allowed; every index becomes
  `tenant_id` + its attribute automatically.
- Add the model to `setup_all_tables()` if it is new (existing models already are).

## Step 2: the DAO

`src/dao/<name>_dao.py`, usually four lines:

```python
class MarketDAO(BaseDAO):
    model_cls = Market
    requires_tenant = True
    cacheable = True      # the tenant's list may be cached
```

Every public method you add must call `cls.require_tenant_id()` itself (a test enforces it). Never pass a table-name
string to `dynamodb_service`; pass the model class.

## Step 3: business logic that isn't a request rule

Anything multi-step or reusable (geocoding, date generation, pricing) goes in `src/business_logic/<name>_logic.py` as
plain functions, as `market_logic.py` does. The handler only shapes the request and the answer. Async chains stay
async end to end.

## Step 4: the handler class

`src/handlers/<name>_management.py`:

```python
class MarketHandler(BaseHandler):
    blueprint_name = "market_management"          # key in route_manifest.json
    model = Market
    dao = MarketDAO
    label, resource = "Market", "markets"         # messages, operation ids (markets.list ...)
    field_rules = {...}                           # only what differs from the derived schema
    searchable, filters, sortable, default_sort   # what ?q, ?<field>=, ?sort= accept
    exposes = ("list", "get", "create", "update")
    lookups = {"status": Lookup(values=STATUS.allowed)}
    ecom_verbs = ("list",)
    read_role, write_role, purge_role             # defaults VIEWER / MANAGER / ADMIN; override per resource

market_management = MarketHandler()               # an NhBlueprint: RouteRegistry mounts it
```

### Field rules (`src/core/api/schema.py`)

| Field | Use for |
|---|---|
| `Str(required, allow_blank, max_length)`, `Int(min, max, coerce)`, `Bool`, `Money(min)` | scalars (`coerce=True` for console form values) |
| `Enum(Constants, ignore_case=True)` | a fixed set; `.allowed` feeds lookup `values` |
| `DateTime`, `Date` | ISO local date-time / ISO date (no offset) |
| `StrList`, `ListOf(item, max_items)` | lists (duplicates dropped for `StrList`) |
| `Obj(**fields)` | a nested typed object; reports every problem with its path (`location.latitude`) |
| `Coordinate` | latitude / longitude with range |
| `nullable=True` | accepts JSON `null` (a console echoing a record back) |
| `feature="x", when_disabled="ignore"\|"refuse"` | tenant-setting-gated fields |

Unknown body fields are `400 VALIDATION_FAILED` with `errors[] = {field, code, message}` automatically.

### Hooks, in order of preference

1. **`build(data)` / `apply(record, data)`**: rules over the record **as it will be saved** (call a shared
   `check(record)` from both, so a patch can't leave it inconsistent). Raise `ValidationFailed`, `Conflict`...; never
   build error responses by hand.
2. **`before_purge(record)`**: raise `Conflict` to refuse (category with items).
3. **`check_found(record)`**: refuse the one record of a unique lookup (discount `/lookup` raises `Gone` when inactive).
4. **`create_record` / `update_record` (async)**: when a step must `await` (market geocoding), do it here, ahead of the
   sync hooks.
5. **`@endpoint("/x/<id>", methods=[...], operation="resource.name", ecom=False)`**: an extra route that isn't a standard
   verb (`/active`, `/update/<id>/status/<status>`). Prefer a lookup or alias if the answer is just a filtered list.

### Aliases (legacy URLs)

- A lookup gives `GET /<field>/<value>`; `get` (`/id/<v>`) and `list` (`/list`) are already aliases of `find`.
- Another URL for the same view: override `_find_aliases()` and return `Alias("/search")` or
  `Alias("/lookup", {"field": "code"}, ecom=True, operation="discounts.lookup")`. An alias fixing `field` but not
  `value` reads the value from `?<field>=`.
- An alias on a status-like endpoint: `aliases=[Alias("/activate/<id>", {"status": "active"})]` on the `@endpoint`.
- Aliases inherit the canonical methods (a PUT and its POST twin) and role; they are separate route entries.
- **Is it really an alias?** Only if the answer is identical. `/active` (computed `available_dates`, unpaginated) is not
  an alias of `/status/Active` (raw records, paginated), so it stays an endpoint.

## Service endpoints (no model, no table)

Not every handler is a resource. A calculation (delivery estimate), a read-only view (order tracking) or an
action has nothing for `BaseHandler` to derive: it needs a model and a DAO. Use the lower layer instead; it is
about 30 lines (`delivery_management.py`, `order_tracking.py`):

```python
delivery_management = NhBlueprint("delivery_management", __name__)       # same name as the manifest key

class EstimateRequest(Schema):                                          # validates the body (unknown fields refused)
    town = Str(required=True, allow_blank=False)
    latitude = Coordinate(limit=90, nullable=True)

@delivery_management.route("/estimate", methods=["POST"], role="MANAGER", ecom=True, operation="delivery.estimate")
async def estimate_delivery():
    message, data = await delivery_logic.estimate(await parse_body(EstimateRequest))   # src/core/api/request_schema.py
    return await success_response(message, data)
```

- `role=` is the minimum staff role (leave it out and add the route to `NON_STAFF_ROUTES` in `route_roles.py` for a
  customer-only route); `ecom=True` opens it to the storefront key; `aliases=[Alias("/legacy/<id>")]` adds a URL.
- `parse_body(Schema)` raises `ValidationFailed` (400 with `data.errors[]`); raise `Forbidden`, `Conflict`,
  `NotFound`... for the rest: the error mapper makes the envelope.
- An order-scoped route that the storefront key can reach must call
  `order_access_allowed(order, Caller.current(), request, required_scope="read")` itself (see "Who is calling").
- Mount it in the manifest like any handler, add it to `SERVICE_BLUEPRINTS` in `scripts/route_table.py` so its
  contract table is generated and tested, and write the same kinds of tests and docs.

## Who is calling (`Caller`)

A request comes from a signed-in staff user (with a role), the tenant's admin key, the storefront key, the platform key
or the console key before sign-in. `check_api_key()` decides which and leaves it on `g`; **handlers and business logic
never read `g.api_scope`, `g.role` or `g.user`**. They ask `Caller.current()` (`src/core/security/caller.py`):

```python
from src.core.security.caller import Caller

caller = Caller.current()
caller.acts_as_admin     # a staff user OR the tenant's admin key: "may do admin-only things" (discount line, order_status on create)
caller.is_staff          # a signed-in staff user (not a key): there is a user and a role
caller.is_storefront     # the storefront (ecom) key: customer-facing, needs an order token for order-scoped data
caller.role              # the staff user's role, None for a key
caller.at_least(UserRole.MANAGER)   # staff role comparison; False for any key
caller.kind              # STAFF | TENANT_ADMIN_KEY | ECOM_KEY | PLATFORM_KEY | CONSOLE_PUBLIC | NONE
```

When to use it, and when not to:

- **Use it for rules inside a handler**: behaviour that differs by caller (`is_admin=Caller.current().acts_as_admin`
  passed into business logic, a VIEWER-only limit, a customer-versus-staff check). Pass the *answer* down to business
  logic (`is_admin=...`, `role=...`), not `g`, so `src/business_logic/` stays free of `request` and `g`.
- **Don't use it to decide whether the route is reachable at all.** That is the route's `role=` (or `route_roles.py`),
  `ecom=True` and the tenant's ecom allow-list, enforced before your code runs. Declare them; don't re-check them.
- **A storefront key reaching an order, invoice or payment is not enough**: it also needs the order's token. Call
  `order_access_allowed(order, Caller.current(), request, required_scope=...)` yourself after loading the order; it
  returns `"admin"`, `"real"` (the order's own token), `"derived"` (a mailed link token) or `None`. There is no
  automatic enforcement. A pay-link route calls `validate_pay_link_token(request, invoice_id, Caller.current())`.
- **A link token is not a kind of caller.** It is a credential the storefront key presents; the two functions above
  check it per order or invoice.
- Staff sessions count as `acts_as_admin` (as `api_scope == "admin"` always did); use `is_staff` or `at_least()` when
  the difference between a key and a person matters (audit actor, role limits).

## Step 5: mount it

1. `src/config/route_manifest.json`:
   - move the blueprint from `unmounted` to `blueprints` (with its `/<prefix>`);
   - add each cacheable read to `cacheable` (real rule, e.g. `GET /api/markets/<field>/<value>`);
   - add every DELETE route to `deletes` as `soft` or `hard` (startup fails if it disagrees with the handler);
   - list every legacy URL you keep only for compatibility under `routes` with
     `{"v1": {"deprecated_on": "YYYY-MM-DD", "replaced_by": "/api/...", "sunset": optional}}`.
2. `src/config/route_roles.py`: **remove** the old module's lines (declared routes need none; entries that remain must
   agree with the handler's roles, a test checks).
3. `tests/route_manifest_full.json` (the legacy suites' manifest): add the new `deletes` entries.

## Step 6: tests

Copy the shape of `tests/test_market_handler.py` (offline on moto; real manifest; fake any external call such as
geocoding):

- create (valid; each required field missing; unknown field; each cross-field rule);
- update (partial, unknown field, rule over the merged record, `If-Match` 412);
- list / `?q` / filters / sort / paging / unknown query parameter `400`;
- every alias returns what its canonical route returns;
- roles (VIEWER can't write; storefront key only reaches its allowed routes);
- **two tenants** never see each other's records;
- add the new field types or rules to `tests/test_schema.py` if you added any.

Then: `python3 tests/test_<name>_handler.py`, `tests/test_route_roles.py`, `tests/test_category_handler.py` (asserts the
mounted list) and the whole suite (`for f in tests/test_*.py; do python3 $f | tail -1; done`).

## Step 7: documents (same change)

| What | Where |
|---|---|
| Postman collection: `scripts/postman/<name>.py` (+ `COLLECTIONS` in `scripts/build_postman.py`), `python3 scripts/build_postman.py <name>`, then `python3 tests/test_postman_collections.py`; example data for alpha in its folder 1 ([HOWTO_POSTMAN.md](HOWTO_POSTMAN.md)) | `postman/` |
| Handler note: what collapsed into verbs, aliases, rules added, behaviour changes to confirm | `docs/new/<NAME>_BASE_HANDLER.md` (copy `MARKET_BASE_HANDLER.md`) |
| Route table | `python3 scripts/route_table.py <name>`; paste between `<!-- route-table:<name> -->` / `<!-- /route-table -->` in the resource's `API_CONTRACT.md` section; add `<name>` to the required set in `tests/test_api_contract_routes.py` |
| Contract text and **revision row** | `API_CONTRACT.md` (every method, every alias, request/response examples, field table) |
| Mounted list, test list | `CLAUDE.md` |
| Audit events for any write you added by hand | `API_CONTRACT.md` §10A event types, `tests/test_audit_coverage.py` |
| Progress | `docs/HANDLER_UPDATE_BACKLOG.md` |
| Consumers | copy `API_CONTRACT.md` to `sw-admin-console` and `sw-shop-front-lambda`; list the behaviour changes for them |

## Pitfalls seen so far

- A model's `from_dict()` returning DynamoDB `Decimal` strings for ints: coerce.
- A legacy handler that "worked" only because nothing validated it (discount `/search` called a DAO method that did
  not exist; activate wrote `"ACTIVE"` where the model compares `"active"`). Read the old code before copying its URL.
- Forgetting the POST twin of a PUT: callers that can't send PUT use it; the table shows both.
- Hard-coded geocoding or other I/O in a sync hook: move it to an async `create_record` / `update_record`.
- Tests asserting the list of mounted blueprints / `deletes` (`test_category_handler.py`) must be updated with the manifest.
- Never put `tenant_id` in a request body or response; the tenant comes from the key or staff session.
- Reading `g.api_scope` / `g.role` in a handler: use `Caller.current()` instead (see "Who is calling").
- A write that skips the audit event: standard verbs get it from `BaseHandler`; an endpoint you add saves through
  `self.save_audited(record, "update", before)` (before = `self.audit_snapshot(record)` taken before the change), and
  business logic with a richer event uses `audit.save(...)`. Records that must change together with their events
  (a cascade across tables) use `transact_save([(dao, record), ...], *audit.op(event))`. See `docs/AUDIT_COVERAGE_REQUEST.md`.
