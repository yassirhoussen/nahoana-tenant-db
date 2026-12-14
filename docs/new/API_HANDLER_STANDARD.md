# API schema and handler standard (DRAFT for owner approval)

**Status:** proposal, 2026-12-09, written after the owner asked (2026-12-09) for **one new API schema and
one coding template that every handler follows**, applied in a single pass after the last phase (see
[`HANDLER_UPDATE_BACKLOG.md`](../HANDLER_UPDATE_BACKLOG.md)). Nothing here is built. Because there is no
customer yet, **breaking the current routes and shapes is allowed**; `nahoana-core-front` and
`nahoana-tenant-admin` adapt to the new contract once, at the end.

What Phase 4 already fixed and this keeps: the `{message, data}` envelope on every response, `error_code`
beside it, explicit field allowlists, `AuthError` / `UserRuleError`, claims for uniqueness, route -> role
table, typed models, no `jsonify` in handlers.

The class behind the template is specified in [`new/BASE_HANDLER_SPEC.md`](BASE_HANDLER_SPEC.md).

## 1. Contract (what callers see)

**Routes: resource-oriented, one pattern.** `/api/<resource>` (plural noun) and:

| Action | Route | Success |
|---|---|---|
| list | `GET /api/<resource>` | `200`, `data: [...]`, `pagination` |
| read one | `GET /api/<resource>/<id>` | `200` |
| create | `POST /api/<resource>` | `201`, `Location`-style `data` is the created record |
| replace/patch | `PATCH /api/<resource>/<id>` (partial); `PUT` only where a full replace is meaningful | `200` |
| delete | `DELETE /api/<resource>/<id>` | `200`, `data: {id}` (soft delete stays soft) |
| sub-resource | `/api/<resource>/<id>/<sub>[/<sub_id>]` | same verbs |
| action | `POST /api/<resource>/<id>/<verb>` (e.g. `cancel`, `refund`, `unlock`) | `200` |
| bulk | `POST /api/<resource>/bulk`, `PATCH /api/<resource>/bulk` | `200`, `data: {succeeded: [], failed: []}` |

This replaces `/create`, `/list`, `/id/<id>`, `/get/by/<a>/<b>`, `/update/<id>`, `/bulk-create`, `/delete/<id>`,
`/list/status/<s>` (a status is a filter: `?status=`).

**Envelope** (unchanged): `{"message": str, "data": any|null}` + optional `pagination`.
**Errors** always carry a stable `error_code` (UPPER_SNAKE) beside `message`; `data` is `null` except for
validation errors, where it is `{"errors": [{"field": "price", "code": "REQUIRED", "message": "..."}]}`.

**Status codes (one meaning each):** `200` ok, `201` created, `400` malformed request or unknown/invalid
field, `401` not authenticated (with `SESSION_*`), `403` authenticated but not allowed (`ROLE_FORBIDDEN`,
`FEATURE_DISABLED`, order token), `404` not found (also another tenant's record), `409` conflict with current
state (duplicate, wrong status, last admin), `422` well-formed request that breaks a business rule,
`429` rate limited, `500` bug (never carries internal text; carries `request_id`).

**Types on the wire:** money and quantities as decimal **strings**; timestamps ISO-8601 UTC with `Z`; IDs
opaque strings; booleans real JSON booleans (no `normalize_bool` string handling in handlers); enums as
the constant's string; absent vs `null` documented per field; no field ever echoes a secret.

**Lists:** `?limit`, `?cursor` (opaque), `?q`, field filters named after the field (`?status=`, `?from=`,
`?to=`), `?sort=<field>` / `?order=asc|desc`. One implementation, declared per route (which fields are
filterable/sortable), not re-coded per handler.

**Every response** carries `X-Request-Id`; errors repeat it as `request_id`.

## 2. Code template (what every handler looks like)

Layers stay: handler -> business logic -> DAO -> service. The handler is thin and declarative.

```python
# src/handlers/orders/routes.py
@route(orders, "POST", "/", role=MANAGER, feature=None, callers=STAFF_AND_KEYS,
       body=CreateOrderRequest, response=OrderResponse, status=201)
async def create_order(ctx, body: CreateOrderRequest):
    order = await OrderLogic.create(ctx.caller, body)      # all rules live here
    return Created(OrderResponse.from_model(order))
```

- **`@route(...)`** declares, in one place: method and path, minimum `role`, required `feature`, which
  `callers` may use it (staff session, tenant admin key, ecom key, platform key, link token), the
  request schema (`body=`/`query=`), the response schema and success status. It registers the route in the
  route table (replacing the hand-kept `route_roles.py`, still checked by a coverage test).
- **Request schemas** are typed classes (like models, never opaque dicts): declared fields, types,
  required/optional, enums, unknown fields -> `400` naming them (the allowlist rule), validation errors
  collected into the `errors[]` shape above. `ctx.body` is already validated when the handler runs.
- **`ctx`** (request context, built once by the lifecycle): `tenant`, `caller` (kind, role, user id),
  `request_id`, `client_ip`. Handlers never read `g`, `request.headers` or `api_scope` directly.
- **No `try/except` in handlers.** Business logic raises typed exceptions (`NotFound`, `Conflict`,
  `RuleViolation`, `Forbidden`, ... each with `status` + `error_code`, in `src/exceptions/`); one app-level
  error handler turns them (and `AuthError`, `UserRuleError`) into responses, and any other exception
  into a `500` with `request_id` and a logged traceback. `str(e)` never reaches a response.
- **Return values** are `Ok(data)`, `Created(data)`, `Page(items, next_cursor)`, `Deleted(id)`;
  the lifecycle builds the envelope, so `success_response` / `error_response` are no longer called from
  handlers (they stay as the lifecycle's tools).
- **Order access** (`X-Order-Token` and link tokens) becomes a declared `access=ORDER_TOKEN(scope="read")`
  on the route, enforced by the lifecycle after the order is loaded by `ctx.load_order(id)`; a handler can't
  forget it (today each handler calls `order_access_allowed()` by hand).
- **Transactions and audit:** business logic writes through one unit-of-work helper that accepts the
  main write plus its claims and its audit record (Phase 4B), so handlers never call `transact_write`.
- **Files:** one package per resource: `routes.py` (handlers), `schemas.py` (request/response classes);
  rules stay in `src/business_logic/`. A handler file over ~300 lines is split by sub-resource.
- **Logging:** the lifecycle logs one structured line per request (tenant, caller, route, status, ms);
  payloads are never logged; handlers log nothing routine.
- **Naming:** functions `<verb>_<noun>` matching the route; schemas `<Verb><Noun>Request` / `<Noun>Response`.

## 3. Tests every route must have (generated where possible)

Shape (envelope, status, `error_code`), role matrix (each role against the declared minimum), caller kinds,
tenant isolation (another tenant's id -> `404`), validation (unknown field, wrong type, missing required),
feature gate, and the order-token rule where declared. One parametrized suite reads the route declarations,
so a new route is covered by adding its declaration.

## 4. Order of work

1. Build the framework once (`@route`, schemas, `ctx`, error mapping, response types, list helper,
   unit of work). Port `user_management` and `tenant_management` first as the reference implementation.
2. Port resource by resource in the order of the backlog (small first: delivery, markets, categories,
   discounts; then clients, items; then orders, preorders, invoices, payments, pay-link; analytics last).
3. Delete what the standard replaces (`route_roles.py` hand table, per-handler checks, `jsonify` leftovers,
   `admin_management.py`, duplicate stats routes).
4. Publish `API_CONTRACT.md` as one new major version; `nahoana-tenant-admin` and `nahoana-core-front` adapt once.

## 5. Decisions needed from the owner

| # | Question | Recommendation |
|---|---|---|
| S1 | Adopt resource-style routes (section 1) and drop `/create`, `/list`, `/id/...`? | Yes: no customers, and the old names are the main source of inconsistency. |
| S2 | Request/response schema classes hand-written, or add a library (e.g. pydantic)? | Hand-written typed classes, consistent with the "typed models, never opaque dicts" rule and the Lambda size limit; a library is acceptable if the owner prefers it. |
| S3 | `@route(...)` declaration replacing the separate route table, `@require_feature` and hand-written checks? | Yes; keep a coverage test. |
| S4 | When is the handler pass done: after Phase 10, or before Phase 9 (first production tenant)? | **Before Phase 9**: the first external tenant should never see the old routes. Phase 10 (Sweet Vanilla) is the only consumer of the old shapes, and its migration plan can target the new contract. |
| S5 | Version the API (`/api/v2`) or replace in place? | Replace in place; no customer to protect. Revisit once a tenant is live. |
| S7 | Introduce a `BaseHandler` (shared request handling, standard CRUD) together with `@route`? | Yes, hybrid: class for defaults and shared behaviour, `@route` per method for the contract. Specified in [`new/BASE_HANDLER_SPEC.md`](BASE_HANDLER_SPEC.md). |
| S6 | Keep `{message, data}` or move to bare data + problem-details errors? | Keep: Phase 4 and both consumer repos already assume it. |
