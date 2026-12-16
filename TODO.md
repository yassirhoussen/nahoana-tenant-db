# TODO: fixes, improvements and roadmap

Markers: `[missing]` not implemented · `[verify]` needs checking · `[idea]` proposal, not started · `[workaround]` temporary fix in place.
Status suffixes: `__BLOCKED__` waiting on something else · `__BACKLOG__` left aside on purpose.
Resolved items are deleted, not marked fixed: git history is the record.

---

## nahoana-tenant-db: multi-tenancy (seeded 2026-12-07)

Design: `docs/MULTI_TENANCY_REQUEST.md`. State: `WORK_STATE.md`. Items below
this section were carried over from `sw-db-lambda` at `e180593`; resolved
history was dropped (it stays in `sw-db-lambda`).

Phases come from `docs/MULTI_TENANCY_ROADMAP.md`, which holds the scope and exit criteria; only status is tracked here.

- `[missing]` Phase 4 follow-ups (steps 4.1–4.8 and Phase 4B (audit log) built 2026-12-09 (4.8 = reset keyed by workspace + username, password-rules route, username rule, override routes ADMIN), tested offline, **not deployed**): (1) **before deploying to any environment with existing users**: run `scripts/backfill_user_claims.py --apply`, re-apply the IAM policies (`UpdateItem`, `UpdateTimeToLive`, `DescribeTimeToLive`), run `POST /api/platform/setup-db` (creates `TenantSlugs`, `StaffSessions`, `AuthAttempts`, `UserClaims`, `AuditEvents`, `PlatformAuditEvents`) and set `X_API_KEY_CONSOLE`; give each existing tenant a slug claim (`provision_tenant.py --slug <slug>` claims the default `slug = tenant_id` for tenants created before Phase 4); (2) `nahoana-tenant-admin`'s confirmation of the route -> role table (entries marked "to confirm": `override-status`, `override-items`, `override-address`), the case rules (4.21) and the password rules (4.Q10); (3) record-level permissions (4.Q6, drafted later); (4) live checks of the staff flow against the test function (Phase 3 style: `tests/live_*`); (5) hide SUPER_ADMIN accounts from a tenant ADMIN's `GET /users/list`? (not decided). Phase 4B: audit log.
- `[missing]` **Operator tenant `nahoana` in AWS (test, then prod): not done anywhere**; no platform call except `setup-db` works until it exists. Checklist: `docs/HOWTO/HOWTO_PLATFORM_OPERATORS.md` section 8; go-live entry: `docs/PROD_GO_LIVE_CONFIGURATION.md` section 8A.
- `[future]` Deferred Phase 7 items and adding a GSI to live shared tables: `docs/FUTURE_RELEASES.md`.
- `[missing]` Phase 5 follow-ups (tax by destination, `taxes[]`, currency, French/English emails built 2026-12-14, tested offline, **not deployed**): (time zone in cutoffs and "today", and metric-only units, built 2026-12-15); copy `API_CONTRACT.md` (7.22) to the consumer repos. Record: `docs/multi-tenancy/PHASE_05_LOCALIZATION.md`.
- `[missing]` Phase 6 follow-ups (JSON logs, EMF metrics, per-tenant request limits and daily email cap built 2026-12-14, tested offline and live on the test function, **not deployed to prod**): owner to confirm the default numbers (6.Q1), the alarm recipients (6.Q2), log retention (6.Q3) and prod reserved concurrency (6.Q4); apply `deploy/cloudwatch/alarms.yaml` (needs an SNS topic); a CloudWatch dashboard per tenant and the load-test exit check (tenant A hits 429 while B stays normal) on the test function; copy `API_CONTRACT.md` (7.23) to the consumer repos.
- `[missing]` Phase 7: tenant lifecycle. Platform API (list/get, suspend/reactivate, issue/revoke keys, export/offboard/delete with 90-day retention to the private bucket, `X-Platform-Operator` caller recording, 90-day key rotation flag) built 2026-12-14, tested offline, **not deployed**. Owner to: apply `deploy/s3/offboarding-bucket-policy.json` and the role policy, confirm 7.Q5 to 7.Q7, and get the front end and admin console to validate key rotation (checklist in the Phase 7 doc); copy `API_CONTRACT.md` 7.24 and 7.25 to the consumer repos. Still missing: point-in-time recovery on table creation, single-tenant restore procedure, migration runner, create/settings through the API. Record: `docs/multi-tenancy/PHASE_07_TENANT_LIFECYCLE.md`.
- `[future]` Phase 8: usage metering moves to its own repo and Lambda, with its own analysis; nothing to build here. `docs/FUTURE_RELEASES.md`, `docs/multi-tenancy/PHASE_08_USAGE_METERING.md`.
- `[missing]` Phase 9: first production tenant (go-live runbook and gate)
- `[missing]` Phase 10: Sweet Vanilla migration
- `[missing]` **Copy `API_CONTRACT.md` to `nahoana-core-front`** per the API Contract Sync rule. __BACKLOG__: deferred by the owner on 2026-12-07 until setup is complete (Phase 1 record, 1.4). The owner applies it in that repo.
- `[missing]` **Before the first deploy to the prod function** (the complete list, state read 2026-12-14: `docs/PROD_GO_LIVE_CONFIGURATION.md`; the notes below are the 2026-12-08 summary) (same AWS account as Sweet Vanilla; deferred to Phase 9, owner 2026-12-08). Done 2026-12-08 (owner, verified read-only): handler `quart_app.handler`, runtime and sizes (3.5), `TABLE_PREFIX=nh_`, `X_API_KEY_PLATFORM`, `ORDER_LINK_TOKEN_SECRET` / `PAY_LINK_TOKEN_SECRET` (different from test's), `SES_SHARED_SENDER`, role policy (matches `deploy/iam/prod-role-policy.json`). Left:
  - **set `ENVIRONMENT=production`** on the prod function: without it the app runs as `development` (DynamoDB endpoint `http://localhost:8000`, so every request fails, and the `nh_`-only startup guard is skipped)
  - **reserved concurrency 2** on the prod function (3.5; currently none)
  - deploy: `build_lambda.sh --stage prod --func_name <prod> …` (asks for approval), then `GET /api/health`
  - create every table once (`POST /api/platform/setup-db`; ~80 s, so give the client a long timeout)
  - each tenant and its keys (`scripts/provision_tenant.py --env-file .env`), then its settings (`scripts/tenant_settings.py --env-file .env … set` and `validate`); the operator user needs a prod equivalent of `deploy/iam/operator-test-policy.json` for `nh_*` (minus `nh_test_*`) only when that's needed (Phase 9)
  - a tenant with its own sender: add its SES identity to both roles' SES statement
  - (the test function is fully set up and passed the Phase 3 exit check, 2026-12-08: use it as the reference)
- `[idea]` `sw-db-lambda`'s untracked request docs at fork time
  (`CONSENT_RECORD_…`, `PAYMENT_IDEMPOTENCY_…`, `REPORTING_…`, etc., written
  for `nahoana-core-front`) were not copied. Decide whether they're requests
  to this backend instead.

---

## Open items carried over from sw-db-lambda

### [idea] Apply the same `client_id` ownership check to `POST /api/orders/create`
The admin console's `/orders/create` flow trusts an admin-supplied `client_id` from a
query param with no independent backend verification — currently mitigated only by the
console's own MANAGER+ role gate, not by this backend. Low priority since it requires the admin key (already broadly trusted) and staff already
have to be logged in with an elevated role to reach it. Also structurally different:
`order_management.py`'s create handler requires an existing `client_id` outright (no
inline client object to match against), so `client_identity_matches()` doesn't
transplant directly — would need its own design if ever prioritized.


### [verify] `DYNAMODB_HOST` config mismatch
`src/config/config.py` actually reads env var `host` (lowercase, no prefix) for the
DynamoDB endpoint override, not `DYNAMODB_HOST` as documented in CLAUDE.md and used
throughout local-dev instructions. Discovered while trying to sandbox a verification
script — the override silently had no effect and the script hit real AWS DynamoDB
instead of localhost. Low urgency (doesn't affect prod, where the endpoint is omitted
entirely) but worth fixing so local/test overrides behave as documented.

---

## [idea] Migrate from Quart to Starlette

**Why:** Quart pulls in ~4.5MB of unused dependencies (Flask, werkzeug, jinja2,
hypercorn, aiofiles, itsdangerous, blinker). Starlette's full dep tree is a single
package — `anyio` (~200KB). Same ASGI model, same async handlers, Mangum works
unchanged. Estimated zip size reduction: ~4MB. Cold start reduction: ~300–500ms.

**What we actually use from Quart** (the complete list):
- `Blueprint` → `Starlette Router`
- `request.get_json()` → `await request.json()`
- `request.args` → `request.query_params`
- `request.headers` → `request.headers` (identical API)
- `jsonify(...)` → `JSONResponse(...)` from starlette.responses
- `@app.before_request` → Starlette `Middleware` or a base route guard function
- `@app.errorhandler(404/500)` → Starlette `exception_handlers` dict on app init
- `@app.route(...)` on `quart_app.py` → `Route(...)` in a routes list
- `Quart(__name__)` → `Starlette(routes=[...], middleware=[...], exception_handlers={...})`

**What disappears entirely (already dead code):**
- `session` — only used in `auth_service.py` and `session_service.py`, neither wired to any route. Both files get deleted.
- `@app.json_encoder = DecimalEncoder` — replace with a custom `JSONResponse` subclass in `src/utils/response.py` that handles `Decimal` serialization.

**Migration map — file by file:**

### `quart_app.py` → rewritten

```python
# Before
from quart import Quart, jsonify, request
app = Quart(__name__)
app.json_encoder = DecimalEncoder
@app.before_request
async def check_api_key(): ...
app.register_blueprint(order_management, url_prefix="/api/orders")

# After
from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.middleware import Middleware
app = Starlette(
    routes=[Mount("/api/orders", routes=order_management.routes), ...],
    middleware=[Middleware(ApiKeyMiddleware)],
    exception_handlers={404: not_found_handler, 500: server_error_handler},
)
```

### `src/utils/response.py` → updated

```python
# Before — Quart jsonify
from quart import jsonify
async def success_response(...):
    return jsonify({...}), status_code

# After — Starlette JSONResponse with Decimal support
from starlette.responses import JSONResponse
class _DecimalJSONResponse(JSONResponse):
    def render(self, content) -> bytes:
        return json.dumps(content, cls=DecimalEncoder).encode()

def success_response(...):
    return _DecimalJSONResponse({...}, status_code=status_code)
```

Note: `success_response` and `error_response` no longer need to be `async` —
Starlette response objects are constructed synchronously.

### Every handler file (15 files) — mechanical changes

| Before (Quart) | After (Starlette) |
|---|---|
| `from quart import Blueprint, request` | `from starlette.routing import Router` + `from starlette.requests import Request` |
| `x = Blueprint("x", __name__)` | `x = Router()` |
| `@x.route("/path", methods=["POST"])` | `@x.route("/path", methods=["POST"])` — identical |
| `async def handler():` | `async def handler(request: Request):` — request passed explicitly |
| `data = await request.get_json()` | `data = await request.json()` |
| `params = request.args.get("x")` | `params = request.query_params.get("x")` |
| `return await success_response(...)` | `return success_response(...)` — no await |
| `return await error_response(...)` | `return error_response(...)` — no await |
| `return jsonify({...}), 410` | `return JSONResponse({...}, status_code=410)` |

### `src/services/auth_service.py` + `src/services/session_service.py` → deleted
Both are dead code (never imported by any active route). Session-based auth is not
used — the global `X-API-KEY` check handles all auth.

### `requirements-prod.txt` → updated
```
# Before
quart
aiohttp
mangum

# After
starlette
aiohttp
mangum
anyio[asyncio]   # Starlette's only required dep; drives the async event loop
```

### `build_lambda.sh` → add Quart dep stripping
Until migration is complete, add to the cleanup block:
```bash
rm -rf lambda_package/flask lambda_package/werkzeug
rm -rf lambda_package/jinja2 lambda_package/markupsafe
rm -rf lambda_package/hypercorn lambda_package/h11 lambda_package/h2
rm -rf lambda_package/aiofiles lambda_package/itsdangerous
rm -rf lambda_package/blinker lambda_package/click
```

**Estimated effort:** 1–2 days.  
**Risk:** Low — purely mechanical substitutions. No business logic changes. Mangum
is framework-agnostic (pure ASGI). All DAO, model, business logic, and service
layers are untouched.  
**Recommended approach:** migrate one blueprint at a time, verify with Postman
after each, merge when all 15 are done.  
**Do not start mid-feature.** Complete any in-progress endpoint work first, then
do the migration as a standalone PR with no other changes.

---

## [idea] Handler Boilerplate Reduction — Decorator + Shared Helpers

**Why:** Audited all 14 files in `src/handlers/`. Most repeated boilerplate is
NOT decorator-shaped (varies too much per call site — different DAOs, enums,
filter predicates) and is better solved with plain helper functions. Only one
pattern is a clean decorator.

**1. `@handle_errors` decorator** — the only genuine decorator candidate.
~148 occurrences of `except Exception as e: return error_response(...)` across
12/14 files (only `admin_management.py` and `order_tracking.py` have none).
Identical shape every time; only the status code and message prefix vary —
both easy decorator args:
```python
def handle_errors(status=400, prefix="Error"):
    def decorator(fn):
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            try:
                return await fn(*args, **kwargs)
            except Exception as e:
                logger.error("%s: %s", prefix, e)
                return await error_response(f"{prefix}: {str(e)}", status_code=status)
        return wrapper
    return decorator
```

**2. Body-required check (partial decorator win)** — ~69 occurrences of
`data = await request.get_json(); if not data: return error_response(...)`.
A decorator can inject `data` as a kwarg and short-circuit on empty body, but
many handlers add extra required-field checks right after that a decorator
can't express — only kills the "empty body" half of the pattern.

**3. Offset-cursor pagination helper (highest-value, non-decorator)** —
~11 near-identical ~20-line blocks (already documented in CLAUDE.md as a
copy-paste pattern) in category/discount/market/client/invoice/item/order(×2)/
user/payment handlers. The base64/json offset-cursor encode/decode logic is
byte-for-byte identical every time. Extract as a plain utility:
`paginate_filtered_list(all_items, limit, cursor) -> (page, next_cursor)`.
Bigger win than the decorator — cuts ~10-15 lines per occurrence.

**Not decorator-shaped — plain helper functions instead:**
- Fetch-by-ID-or-404 (~112 occurrences) → `get_or_404(DAO, key, entity_name)`
- Status validate/normalize match/case blocks (~6, different enum per call) →
  `normalize_status(raw, enum_cls, valid_values)`
- Bulk create/update loops (8 endpoints) → callback-taking helper; per-entry
  validation differs too much (discounts need scope-conditional fields, users
  need uniqueness checks) to share one implementation directly
- Client-name enrichment duplicated in `invoice_management.py`,
  `order_management.py`, `analytics.py` → `attach_client_names(records)`
- `item_management.py`'s 7x sub-object rehydration
  (`[cls(**x) if isinstance(x, dict) else x for x in existing]`) →
  file-local `_hydrate_list(raw, cls)` helper

**Also noticed while auditing:** `item_management.py`'s `create_item` (and
likely other endpoints in that file — not yet fully audited) uses raw
`jsonify({"type": ..., "message": ...})` tuples instead of the standard
`success_response`/`error_response` helpers used everywhere else. Inconsistent
response envelope shape — should be normalized to match the rest of the API
before or alongside this cleanup.

**Recommended order:** #3 (pagination helper) first — biggest line reduction,
zero behavior risk. Then #1 (`@handle_errors`) applied file-by-file. Do the
`jsonify` → `success_response`/`error_response` normalization in
`item_management.py` as its own small pass, since it's a response-shape bug
fix rather than a refactor.

---

## Ideas & Roadmap

### [idea] Item Multi-Category Support + Shared Customization Group Library
Two related data-model gaps found while answering a question about category
limits: (1) `Item.category_id` is a single scalar — an item can only belong
to one category, and the `CategoryIndex` GSI meant to support category
lookups is dead code (every lookup is actually a full-table scan via
`find_by_attribute`); (2) `CustomizationGroup`/`CustomizationChoice` are
100% embedded per-item with no DAO or cross-item identity, so the same
group (e.g. "Flavor Selection") must be recreated by hand on every item that
uses it, and `ItemOption.capacity` has no explicit link to a specific group.

Full design — new `ItemCategoryLinks` join table (category_id HASH / item_id
RANGE + `ItemIndex` GSI, replacing the scan with indexed queries, with
per-`(item, category)` `sort_order`), a promoted standalone
`CustomizationGroups` table + DAO with `Item.customization_group_ids[]` /
`ItemOption.customization_group_ids[]` associations, add/remove/set
endpoints mirroring the existing `related_items` action pattern, migration
scripts, and a `category_id` / embedded-`customization_groups[]` compat shim
so the rollout is additive (verified against Sweet Vanilla's admin console and
storefront checkouts — no consumer changes required to ship) —
is written up in `docs/ITEM_MULTI_CATEGORY_REQUEST.md` and
`docs/CUSTOMIZATION_GROUP_LIBRARY_REQUEST.md`. Not started.

### [idea] Sales Reporting — Hourly / Daily / Monthly Email Summaries
Automated sales summary emails sent on a schedule (hourly, daily, monthly). Reports include gross sales, net sales, tax, tips, discounts, fees, top-selling items/categories, customer counts (new vs. returning), and hourly sales breakdown. Design should mirror the Square-style daily summary format.

- Multi-tenant: each tenant (market/location) configures their own report schedule, recipient list, and branding.
- Email templates must be customizable per tenant (logo, store name, color theme, language).
- Support a time-bound view parameter so the report shows progress within a window (e.g. "sales so far today as of 3 PM") — useful for mid-day check-ins.
- Triggered by a scheduled Lambda/cron job calling an internal stats endpoint; results assembled and dispatched via SES.
- Stats source: `GET /api/stats` analytics endpoints (to be extended as needed).

**Proposed implementation:**
1. **Trigger** — EventBridge (CloudWatch Events) cron rules, one per cadence (hourly/daily/monthly), invoking a new route (e.g. `POST /api/stats/reports/dispatch`) on this same Lambda. Can be invoked directly by EventBridge or through API Gateway with the standard `X-API-KEY` header.
2. **Multi-tenant fan-out** — new `ReportSchedule` model/table (`market_id`, `frequency`, `recipients[]`, `branding`, `timezone`). Handler loops over active schedules due to run, computes the window in the tenant's timezone, and pulls data via direct in-process calls into `src/handlers/analytics.py` logic (not HTTP round-trips).
3. **Rendering** — new template `src/email_template/sales_summary.py` following the existing `generate_..._email(data)` pattern (HTML + plaintext), parameterized by tenant branding from `ReportSchedule`/market record.
4. **Dispatch** — reuse `src/services/email_service.py` (SES); wrap sends in try/except per-tenant so one failure doesn't block the batch, matching the fire-and-forget pattern used in payment/inquiry flows.
5. **Time-bound "as of X" view** — just a query param capping the internal stats window end at `now` instead of end-of-day; no extra infra needed since analytics queries are already time-range based.

Open decision: new route on this backend (reuses DAOs/config directly, recommended) vs. a separate scheduler Lambda.

### [idea] Order Prep Reminders — Daily / Hourly Digest for Pickup & Delivery
Automated reminder emails (and/or push notifications) alerting staff about orders that have been received and still need to be prepared for pickup or delivery.

- Digest cadence: configurable per tenant (e.g. every hour during business hours, or once per day at opening time).
- Multi-tenant: each location manages its own reminder schedule and recipient list.
- Filters: only include orders in actionable statuses (e.g. `Confirmed`, `In Preparation`) with a pickup/delivery date within the upcoming window.
- Should group orders by delivery method (pickup vs. delivery) and sort by scheduled time.
- Ties into the existing order status model (`OrderStatus` in `src/models/constants.py`).

### [idea] Package Delivery — Third-Party Carrier Integrations
Integration with external shipping/delivery carriers to generate labels, track shipments, and update order delivery status automatically.

Carriers to support:
- **FedEx** — FedEx Web Services / REST API
- **Canada Post** — Canada Post Developer Program API
- **UPS** — UPS Developer Kit API
- **DHL** — DHL Express API
- **Dragonfly** — local/regional courier integration

Key features:
- Label generation from order shipping address at time of fulfillment.
- Tracking number stored on the order; status polled or webhook-updated.
- Carrier selection configurable per market/tenant.
- Abstracted behind a common `ShippingService` interface so carriers are interchangeable.
- Ties into order status transitions: label created → shipped → delivered.

### [idea] Push Notification Endpoint
A dedicated endpoint (e.g. `POST /api/notifications/push`) to send real-time push notifications to staff and/or customers.

- Device token registration endpoint (store tokens per client/user, per platform: iOS/Android/web).
- Notification types: order status change, payment received, new order, prep reminder, delivery update.
- Provider abstraction: support Firebase FCM (primary) and APNs (Apple direct) as backends.
- Multi-tenant: notifications scoped to the correct market/location.
- Pairs with the order prep reminder feature above to replace or complement email digests with real-time alerts.

---

## Architecture Ideas

### [idea] SQS + Async Worker Lambda for Fire-and-Forget Work
Extract all fire-and-forget operations (emails, push notifications, carrier label requests) into a second Lambda triggered by an SQS queue. The API Lambda enqueues a message and returns immediately — the worker Lambda consumes and retries on failure.

- Eliminates the current inline `try/except` email blocks that silently swallow failures.
- Free retries via SQS dead-letter queue.
- Zero added latency on the API hot path.
- Decouples email/notification logic from request lifecycle.
- Natural home for the scheduled sales reports and prep reminders (EventBridge → SQS → worker).

### [idea] Caching Layer for Analytics
Analytics endpoints currently scan DynamoDB on every request. As order volume grows this becomes expensive and slow.

Options in priority order:
- **ElastiCache (Redis)** — TTL-based cache for dashboard KPIs (5–15 min stale is acceptable for analytics). Most flexible.
- **DynamoDB DAX** — transparent read-through cache, no application code changes.
- **Pre-aggregated stats table** — a scheduled Lambda writes hourly/daily summary records; dashboard reads those instead of full scans. Most cost-efficient long-term.

### [idea] Auth Upgrade — Per-User JWT Tokens
The global `X-API-KEY` is fine for internal tools but won't scale for third-party integrations (carrier APIs, partner portals, customer-facing tracking). Plan a migration to short-lived JWT tokens scoped per user/tenant, using the existing `UserRole` enum for permission levels. Superseded by the Phase 4 staff token design (`docs/multi-tenancy/PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md`); `auth_service.py` was deleted in step 4.1.

### [idea] `DeliveryDateIndex` GSI for `Order.delivery_date`
`GET /api/orders/list`'s `delivery_date_from`/`delivery_date_to` filter and `sort=delivery_date` (added 2026-07-17, v5.0) run via the existing full-table-scan + Python-filter path — same pattern as `from`/`to`/`status`/`source`/`q` already use, no new index. A real index would need more than a single-attribute HASH GSI: DynamoDB range queries (`≥`/`≤`) only work on a sort key given a fixed partition key, so it'd need a constant or year/year-month-bucketed `order_bucket` HASH + `delivery_date` RANGE key — a new synthetic attribute derived on every create/update, plus finally enforcing `delivery_date` format (currently unvalidated free text — `validate_delivery_date` in `order_logic.py` exists but is dead code) since GSI backfill silently omits items missing a key attribute (orders with no `delivery_date` — allowed today — would need an explicit fallback, not just disappear from list results). Also needs a manual `update-table` GSI addition since `db_setup.py`'s `_ensure_table()` only creates missing tables, it doesn't diff/alter GSIs on existing ones. __BACKLOG__ — revisit if the scan-cap limitation on `/list` filters actually becomes a problem in practice.

### [idea] Inbound Webhook Lambda (Square / Helcim)
Payment provider webhooks (Square, Helcim) should live in their own Lambda, isolated from the main API. A bug in webhook handling can't take down the main API, and the webhook Lambda can be deployed and tested independently.

- `POST /api/payments/webhook/square` — auto-update payment status on Square events.
- `POST /api/payments/webhook/helcim` — process Helcim transaction confirmations.
- Each webhook verifies the provider's HMAC signature before processing.
- Enqueues a status-update message to SQS rather than writing DynamoDB directly.

---

## API Ideas — Operations & Staff-Facing

### [idea] Inventory & Stock Tracking
Items currently have no stock count. Add `stock_quantity` to the `Item` model and expose:

- `POST /api/items/<id>/stock/adjust` — adjust stock with a reason (`restock`, `sale`, `waste`, `manual`). Append to an audit log.
- `GET /api/items/low-stock?threshold=N` — list items at or below threshold.
- Decrement stock automatically when an order moves to `Confirmed`.
- Pairs with the waitlist/sold-out idea below and the sales report digest.

### [idea] Prep Queue / Kitchen View
A lightweight endpoint for the production floor, separate from the full order management flow.

- `GET /api/orders/prep-queue?date=<date>&market=<id>` — orders for the day sorted by pickup/delivery time, with prep status.
- `PATCH /api/orders/<id>/prep-status` — three states: `pending → in_prep → ready`. Intentionally separate from the main `OrderStatus` so kitchen staff don't need full order write access.
- Feeds the order prep reminder digest without requiring a full order update call.

### [idea] Shift / Business Hours Configuration
`GET/PUT /api/markets/<id>/hours` — store open/close times per day of week per market. Used to:

- Gate order placement outside business hours.
- Scope prep reminder digests to actual working hours.
- Drive the hourly sales report window (10 AM – 8 PM, as in the Square report).

### [idea] Waitlist / Sold-Out Handling
When an item hits zero stock, allow customers to join a waitlist.

- `POST /api/items/<id>/waitlist` — capture email + quantity requested.
- `POST /api/items/<id>/restock-notify` — trigger SES to all waitlisted contacts when stock is replenished.
- Low build cost; high customer retention value for limited/seasonal items.

### [idea] Bulk Order Status Update
`PUT /api/orders/bulk-status` — update multiple orders to the same status in one call (e.g. mark all Saturday pickup orders as `Ready` at end of prep). Accepts `order_ids[]` + `status`. Follows the existing partial-success pattern with `updated[]` and `errors[]`.

### [idea] Soft-Delete Recovery
`POST /api/items/<id>/restore` (and equivalent for other domains) to un-delete accidentally soft-deleted records. The data is already present in DynamoDB with `deleted=True` — this just flips the flag. Avoids having to manually patch DynamoDB in production.

### [idea] Order Calendar View
`GET /api/orders/calendar?date=<date>&market=<id>` — all orders for a given day grouped by hour, for production planning. Returns a map of `{ "10:00": [...], "11:00": [...] }` keyed by pickup/delivery hour. Useful for baking-quantity decisions the day before.

---

## API Ideas — Customer-Facing

### [idea] Signed Order Tracking URL
Generate a short-lived signed token at order confirmation time and embed it in the confirmation email. The existing `order_tracking` blueprint (currently 1 route) would serve:

- `GET /api/tracking/<token>` — public, no API key required. Returns order status, estimated pickup time, and line items. Token expires after order is delivered/cancelled.
- Reduces "where is my order?" inbound messages without building a full customer portal.

### [idea] Loyalty / Stamp Card
Simple visit-count and spend-based rewards, no points engine needed.

- `GET /api/clients/<id>/loyalty` — visit count, total spend, current reward tier.
- `POST /api/clients/<id>/loyalty/redeem` — generate a single-use discount code at the threshold (e.g. every 10 macaron boxes = 1 free).
- Counters stored on the `Client` record; incremented when an order reaches `Delivered`.

### [idea] Saved Favorites / One-Tap Reorder
Especially useful for regulars who order the same macaron box weekly.

- `POST /api/clients/<id>/favorites` — save the current cart (list of `orderItems`).
- `GET /api/clients/<id>/favorites` — list saved carts.
- `POST /api/orders/create-from-favorite/<favorite_id>` — creates a new draft order pre-populated with the saved items, prices recalculated at current rates.

---

## API Ideas — Business Intelligence

### [idea] Cohort & Retention Metrics
Extend `GET /api/stats/` with customer lifecycle metrics:

- New vs. returning customer ratio over time (the Square Jun 6 report showed 79% new — worth tracking in-system to spot retention trends).
- Average order frequency per client.
- Revenue concentration: top 20% of clients = what % of revenue?
- Churn indicator: clients with no order in the last N days.

### [idea] Product Performance Score
`GET /api/items/<id>/performance` — a composite score combining units sold, revenue generated, order frequency, and discount dependency. Helps decide what to drop from the seasonal menu vs. what to promote or restock aggressively.

### [idea] Discount Effectiveness Analytics
`GET /api/discounts/<id>/analytics` — redemption count, total revenue influenced, average order size with vs. without the discount, and net margin impact (revenue gained vs. discount cost). Discounts are currently applied but never measured.
