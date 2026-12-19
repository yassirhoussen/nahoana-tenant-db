# BaseHandler specification (DRAFT, to be implemented in the handler pass)

**Status:** `BaseHandler` is built (`src/core/base_handler.py`) and every handler was ported in the handler pass (2026-12-14, `HANDLER_UPDATE_BACKLOG.md`); specification dated 2026-12-09. Originally: implemented when all handlers are
reviewed and ported (the **handler pass**), after the last functional phase and before Phase 9
([`../HANDLER_UPDATE_BACKLOG.md`](../HANDLER_UPDATE_BACKLOG.md)).
**Companion to:** [`API_HANDLER_STANDARD.md`](API_HANDLER_STANDARD.md) (the contract and the template;
this file specifies the class behind it). Decision S7 there: BaseHandler + `@route`, hybrid.
**Repo rules that apply:** typed classes, never opaque dicts; exceptions in `src/exceptions/`; helpers in
`src/utils/`; models hold only classes; async everywhere; no new runtime dependency (Lambda size).

## As built (2026-12-12): the lighter variant

> **The current, as-built guide is [`BASE_HANDLER.md`](BASE_HANDLER.md).** This section is the first cut and is partly out of date (schemas are now derived from the model, the verbs are `list get find create update delete purge bulk_*`, the error mapper, lifecycle hooks and `GET /api/versions` exist, and categories are ported).

The first implementation follows the owner's direction to **extend Quart's `Blueprint` instead of replacing
routing**, not the class-with-`@route`-registry design below. What exists:

| Piece | File | Notes |
|---|---|---|
| `NhBlueprint` | `src/core/api/nh_blueprint.py` | `Blueprint.route()` plus optional `role`, `ecom`, `fields`, `many`, `operation`, `since`, `until`. Routes that declare nothing behave as before. |
| `RouteRegistry` | `src/core/api/route_registry.py` | Reads `src/config/route_manifest.json` (cached for the container's life), finds every blueprint in `src/handlers` and mounts it under each API version (`/api/v1/...`) plus the unversioned alias; `mount()` also publishes each `NhBlueprint`'s declared routes (`spec_for()`). |
| `TTLCache` | `src/services/cache.py` | The reusable cache; `BaseDAO` uses the default instance. |
| `Schema`, `Str`, `Int`, `Bool`, `Money`, `Enum`, `Raw` | `src/core/api/schema.py` | Hand-written typed schemas (no library). `parse()` collects errors; `dump()` is the only way a model leaves the API; a field can be tied to a tenant feature (`feature=`, `when_disabled="ignore"/"refuse"`). |
| `ListQuery` | `src/core/api/list_query.py` | The `?q`, filter, `?sort`/`?order` and offset-cursor logic every list handler repeated. |
| `BaseHandler`, `@endpoint` | `src/core/base_handler.py` | An `NhBlueprint` that serves the five standard routes from declarations. |
| `ok()`, `created()` | `src/core/api/response.py` | Replace the `Ok` / `Created` result types: same envelope as `success_response`, data first. |

Differences from the draft below: routes stay Quart routes (no `ctx` object, no result classes, no unit of work
yet); the standard verbs are methods named `list_records`, `get_record`, `create_record`, `update_record`,
`delete_record` (Quart's Blueprint already owns `get`, `patch`, `delete`); the standard URLs are the API's
existing ones (`/list`, `/id/<id>`, `/create`, `/update/<id>`, `/delete/<id>`), changeable per handler through
`paths`. Schemas are **required**: a handler exposing `create` must declare `create_schema`, one exposing `patch`
`patch_schema`, every handler `response_schema`, checked when the class is defined (`HandlerDeclarationError`).
Not built yet: the unit of work (so audit events for multi-record handlers), the app-level error mapper
(`NhBaseException`), generated OpenAPI, the lifecycle hooks (`Deprecation`/`Sunset` headers, `410`) and
`GET /api/versions`. No existing handler has been ported yet.

## 1. Purpose

Every handler today repeats the same work by hand: parse the body, check the caller's role / feature / order
token, load a record or return `404`, validate fields, catch exceptions, build the envelope, paginate and
filter lists. `BaseHandler` does that once, the way `BaseModel` and `BaseDAO` do for models and storage, so a
resource handler is small, declarative and uniform, and a new route cannot forget a check.

**Goals:** one place for shared request handling; per-route declarations (role, feature, callers, schemas)
visible next to the code; simple resources are a few lines; complex ones override only what differs.
**Non-goals:** it holds **no business rules** (those stay in `src/business_logic/`); it does not own
app-level concerns (request ID, logging, rate limit, error mapping run for every route, including
non-class routes and platform routes; they stay in app hooks, section 8); no deep inheritance chains.

## 2. Position in the layers

```
Quart app hooks (request id, caller resolution, rate limit, error mapping, logging)
   -> BaseHandler subclass  (declares routes; validates; authorizes; calls logic; shapes the result)
      -> Business logic     (rules, pricing, status cascades; raises typed exceptions)
         -> DAO -> DynamoDB service   (tenant barriers, unchanged)
```

## 3. The class

```python
class BaseHandler:
    # --- declared by each subclass -------------------------------------------------
    resource: str                       # URL segment and message noun: "orders"
    prefix: str | None = None           # default "/api/" + resource
    model: type[BaseModel] | None       # for the standard CRUD
    dao: type[BaseDAO] | None
    logic: type | None                  # business-logic class the CRUD delegates to, if any
    request_schemas: dict[str, type]    # optional named defaults: {"create": ..., "patch": ...}
    response_schema: type | None        # how a record is shown (replaces model.to_dict() at the edge)
    default_role: str = MANAGER         # minimum staff role when a route doesn't say
    default_feature: str | None = None  # feature flag every write needs (None = none)
    default_callers: tuple = (STAFF, TENANT_ADMIN_KEY)
    filters: tuple[str, ...] = ()       # fields allowed in ?field= filters on list
    sortable: tuple[str, ...] = ()      # fields allowed in ?sort=
    searchable: tuple[str, ...] = ()    # fields matched by ?q=
    default_sort: tuple[str, str] | None = None

    # --- provided ---------------------------------------------------------------
    blueprint: Blueprint                # created and registered by the base (section 4)
    async def list(self, ctx) -> Page
    async def get(self, ctx, id) -> Ok
    async def create(self, ctx, body) -> Created
    async def patch(self, ctx, id, body) -> Ok
    async def delete(self, ctx, id) -> Deleted
    async def load_or_404(self, ctx, id) -> BaseModel
    async def load_order(self, ctx, id, access) -> Order      # order-token / link-token rule applied
    def page(self, ctx, items, next_cursor) -> Page
```

The five CRUD methods are **opt-in**: a subclass exposes one by decorating it with `@route(...)`; an
undecorated inherited method is not a route. A subclass that wants the default behaviour writes
`@route("GET", "/") async def list(self, ctx): return await super().list(ctx)` (or the shorthand
`list = BaseHandler.crud("list", role=VIEWER)`).

## 4. `@route` (the per-route contract)

```python
@route(method, path, *,
       role=None,                # minimum staff role; None -> default_role
       feature=None,             # feature flag required (writes), None -> default_feature
       callers=None,             # which credentials may call: STAFF, TENANT_ADMIN_KEY, ECOM_KEY, PLATFORM_KEY,
                                 #   PAY_LINK_TOKEN, ORDER_LINK_TOKEN, CONSOLE_PUBLIC
       access=None,              # record-level rule, e.g. ORDER_TOKEN(scope="read")
       body=None, query=None,    # request schema classes (section 6)
       response=None,            # response schema class
       status=200,               # success status
       summary="")               # one line for generated docs
```

At import time `@route` (a) registers the URL rule on the handler's blueprint, (b) records a `RouteSpec`
(typed class: method, rule, role, feature, callers, access, schemas, status) in a registry. The registry
**replaces** the hand-kept `src/config/route_roles.py` tables (`ROLE_TABLE`, `CONSOLE_PUBLIC_ROUTES`,
`NON_STAFF_ROUTES`, `ECOM_ALLOWED_ROUTES` defaults); `check_api_key()` reads the registry. A route that is
not registered through `@route` does not exist, so there is no unclassified route. The coverage test
(section 10) still asserts every URL rule has a spec.

## 5. Request context and caller

`ctx` is built once per request by the app hook and handed to the handler (handlers never touch `g`,
`request.headers` or `api_scope`):

| Field | Meaning |
|---|---|
| `ctx.tenant` | the `Tenant` (fresh for staff, cached for keys) |
| `ctx.caller` | typed `Caller`: `kind` (STAFF, TENANT_ADMIN_KEY, ECOM_KEY, PLATFORM_KEY, PAY_LINK, ORDER_LINK), `role` (staff only), `user` (staff only), `scope` (link tokens) |
| `ctx.request_id`, `ctx.client_ip` | from `X-Request-Id`, `X-Client-IP` |
| `ctx.body` / `ctx.query` | the validated schema instances (None if the route declares none) |
| `ctx.uow` | the unit-of-work (section 7) |

`Caller` replaces `g.api_scope == "admin"` and `user_logic.Actor`: `caller.is_staff`, `caller.at_least(role)`,
`caller.acts_as_admin`, and the rank guards of `user_logic` take a `Caller`.

**As built (2026-12-14):** `src/core/security/caller.py`, read with `Caller.current()` rather than from a `ctx` (there is no
`ctx` yet). Kinds: STAFF, TENANT_ADMIN_KEY, ECOM_KEY, PLATFORM_KEY, CONSOLE_PUBLIC, NONE; a link token (PAY_LINK,
ORDER_LINK above) is not a kind, it is a credential the storefront key presents, checked by `order_access_allowed()` /
`validate_pay_link_token()`. Every handler uses it; the `user_logic` rank guards still take `Actor` (to move). Purpose and
use: `docs/HOWTO/HOWTO_CREATE_HANDLER.md`, "Who is calling".

## 6. Schemas (typed, never opaque dicts)

Request and response schemas are small classes in `schemas.py` per resource, declared field by field:
name, type, required/optional, default, enum, min/max/length, nested schema, and `read_only` /
`write_only`. Hand-written in the repo's style (as `TenantSettings` and the models are), no library.

- **Request:** unknown fields -> `400` naming each; type and enum errors collected -> `400` with
  `data.errors[] = {field, code, message}` (`REQUIRED`, `INVALID_TYPE`, `INVALID_VALUE`, `TOO_LONG`, ...).
  Booleans must be JSON booleans; decimals accepted as string or number and converted with `safe_decimal`.
- **Response:** `Schema.from_model(model)` is the only way a record leaves the API (secrets and internal
  fields such as `otp`, `failed_window_start`, `access_token_hash` are simply not declared). Replaces
  `to_dict()` / `to_public_dict()` at the edge; models keep `to_dict()` for storage.
- Bulk routes use `Bulk[T]`: entries validated independently, result `{succeeded, failed}`, each failure
  with its own `error_code`.

## 7. Results, errors, and the unit of work

**Results** (typed return values; the base builds the envelope, so handlers never call
`success_response` / `error_response`): `Ok(data, message=None)`, `Created(data)`, `Page(items, next_cursor)`,
`Deleted(id)`, `Accepted(data)`. Message text default: `"<Resource> <verb>"`, overridable.

**Errors:** business logic and the base raise typed exceptions from `src/exceptions/` (each carries `status`
and `error_code`): `NotFound`, `Conflict`, `RuleViolation` (422), `ValidationFailed` (400),
`Forbidden`, `AuthError` / `UserRuleError` (existing, kept as subclasses of one `NhBaseException`), `RateLimited`.
Handlers contain **no `try/except`**. The app-level error mapper converts `NhBaseException` to the envelope, and
any other exception to `500` + `request_id` with the traceback logged (never in the response).

**Unit of work (`ctx.uow`):** collects the writes of one request (record puts/deletes, claim rows, the audit
record of Phase 4B) and commits them with `transact_write`; business logic receives it
(`await OrderLogic.create(ctx, body)`) and calls `uow.put(...)`. Handlers never call `transact_write`
directly. A request with a single write uses the same path.

## 8. Lifecycle: what the base class does NOT do (app hooks)

`before_request`: request ID; resolve the credential into `ctx.caller` and `ctx.tenant`
(today's `check_api_key()`, moved, behaviour unchanged); look up the `RouteSpec` for the matched rule; check
`callers`, `role` (staff), `feature`; apply the per-tenant rate limit (Phase 6).
`after_request`: `X-Request-Id` header; one structured log line (tenant, caller kind, route, status, ms,
never payloads). `errorhandler`: the mapper above. These run for every route, class-based or not.

The base class then performs the per-route steps inside the handler call: parse and validate `body` /
`query`, evaluate `access` (e.g. load the order and check the token), call the method, wrap the result.

## 9. Standard behaviour of the five CRUD methods

| Method | Behaviour |
|---|---|
| `list` | parse `limit`/`cursor` (`parse_pagination_params`), `q` over `searchable`, filters over `filters` (unknown filter -> `400`), `sort` over `sortable` (else `default_sort`); DynamoDB-paginated path when no `q`/filter, full-scan + offset cursor otherwise (the pattern now repeated in each handler); returns `Page`. |
| `get` | `load_or_404`, then `response_schema.from_model`. |
| `create` | validate `request_schemas["create"]`, delegate to `logic.create` if set, else build the model from the schema (never `setattr` from a raw body), generate the ID, `uow.put`; returns `Created`. |
| `patch` | `load_or_404`, validate (partial schema), apply only declared fields, `uow.put`; the tenant barrier is the DAO's, as today. |
| `delete` | soft delete by default (`status="deleted"` / `deleted=True` as the model defines); `Deleted(id)`. |

Defaults suit simple resources (categories, markets, discounts, inquiries). Orders, payments, invoices and
items override or skip them and call their business-logic classes.

## 10. Testing

One parametrized suite generated from the route registry (so a new route is covered by declaring it):
envelope and status; `error_code` on every error; role matrix (each role against each route's minimum);
caller kinds (a storefront key on a staff route, a tenant key on a console route, ...); tenant isolation
(another tenant's id -> `404`); validation (unknown field, wrong type, missing required) -> `400` with
`errors[]`; feature gate; order-token rule where `access=` is declared; the coverage test (every URL rule has a
`RouteSpec`, no stale spec). Unit tests for the base: schema validation, list helper, result wrapping,
error mapping, unit of work (claims + audit in one transaction).

## 11. Files

```
src/core/base_handler.py        # BaseHandler, crud() helper
src/handlers/route.py               # @route, RouteSpec, registry
src/handlers/context.py             # Context, Caller
src/handlers/results.py             # Ok, Created, Page, Deleted, Accepted
src/handlers/schema.py              # Schema base, field types, validation, Bulk
src/handlers/lifecycle.py           # app hooks (moved from quart_app.py)
src/handlers/<resource>/routes.py   # subclass per resource
src/handlers/<resource>/schemas.py  # request/response schemas
src/exceptions/request/request_exceptions.py    # NhBaseException hierarchy (AuthError/UserRuleError move under it)
src/utils/unit_of_work.py           # UnitOfWork over transact_write
```

## 12. Porting plan and acceptance

1. Build the framework; port `user_management` and `tenant_management` first (reference implementation, their
   tests become the framework's integration tests).
2. Port resources smallest first (delivery, markets, categories, discounts, inquiries), then clients, items,
   then orders / preorders / invoices / payments / pay-link, analytics last. Update the backlog rows as each is
   done; delete `route_roles.py` when the last route is ported.
3. **Acceptance:** every URL rule is a registered `@route`; no handler imports `jsonify`, `success_response`,
   `error_response`, `g` or `request.headers`; no `try/except` in a handler; no `str(e)` in a response; all
   suites pass; `API_CONTRACT.md` published as one new major version; `nahoana-tenant-admin` and
   `nahoana-core-front` notified.

## 13. Open points to settle when the pass starts

| # | Question | Leaning |
|---|---|---|
| B1 | Plain subclass of `BaseHandler`, or build on Quart's `MethodView`? | Own class; `MethodView` maps verbs, not our per-route specs. |
| B2 | Instance per request, or one instance per process with `ctx` passed in? | One instance per process (stateless; `ctx` carries request state), like the DAOs' classmethods. |
| B3 | Should `response_schema` be mandatory on every route? | Yes, so no model ever leaves the API unreviewed. |
| B4 | Bulk semantics: all-or-nothing or partial success? | Partial success with `failed[]`, as today; one transaction per entry. |
| B5 | OpenAPI document generated from the registry? | Yes, cheap once specs exist; replaces hand-maintained parts of `API_CONTRACT.md` in time. |
