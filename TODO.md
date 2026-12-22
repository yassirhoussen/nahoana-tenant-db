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

- `[state]` Everything through Phase 7, inventory, the customization library and the V2 contract is **deployed to the test function only** (`test-nahoana-tenant-db`; the 2026-12-19 build is the regrouped source, `35e41e5`, smoke test passed; reserved concurrency 10, memory 1024 MB). **Nothing is deployed to prod.**
- `[missing]` **Branding record deployed?** `TenantBranding` is a new table (`setup-db` creates it, idempotent; the Lambda role needs the same `nh_*` table access as the others). Built and tested offline 2026-12-21, **not deployed**; the consumers (`nahoana-tenant-admin`) read `branding`, `public_mode` and `branding_customized` from `GET /api/tenants/current`. Follow-ups, none started: the platform-key write route for the tenant management console, with the image URL allow-list (`BRANDING_ASSET_ORIGINS`); the `console` block (density, sidebar, landing page); the console team's font list (`BrandingFont`); branding on the platform tenant read (Q5). See `docs/ADMIN_CONSOLE_BRANDING_CUSTOMIZATION_REQUEST.md`.
- `[verify]` Benchmark the storefront routes on the test function (item and category list, order create, pay-link read) cold and warm at 512 and 1024 MB before choosing the prod memory setting; only login (staff, low volume) and health were measured (`docs/SRC_REGROUP_AND_STARTUP_REQUEST.md`). Needs a test tenant with items.
- `[idea]` Filtered/sorted list endpoints scan the whole table and sort in Python (`?q`, `?status`, items/categories always): the main request-time cost as data grows. Not measured.
- `[missing]` **Operator tenant `nahoana` in AWS (test, then prod): not done anywhere**; no platform call except `setup-db` works until it exists. Checklist: `docs/HOWTO/HOWTO_PLATFORM_OPERATORS.md` section 8; go-live entry: `docs/PROD_GO_LIVE_CONFIGURATION.md` section 8A.
- `[missing]` **Consumers (owner applies these in the other repos, deferred until setup is complete):** copy `API_CONTRACT_V2.md` (`V2-0.0.9`) to its two consumers, `nahoana-tenant-admin` and `nahoana-core-front`, and follow `docs/CONSUMER_UPDATE_V2.md`. `API_CONTRACT.md` is frozen at 7.40 (history only); the per-phase copy reminders it carried are superseded.
- `[idea]` V2 contract: add a short "migrating from V1" section (the `/api/v1` prefix, unknown fields now `400`, removed or renamed paths); today only the V2-0.0.1 changelog row records it. Left out on purpose for the first share (owner, 2026-12-18). Consumers read `docs/CONSUMER_UPDATE_V2.md` meanwhile.
- `[missing]` Phase 4 (staff auth) follow-ups: (1) before prod: re-apply the IAM policies (`UpdateItem`, `UpdateTimeToLive`, `DescribeTimeToLive`) and set `X_API_KEY_CONSOLE` (`setup-db` creates the tables; no `backfill_user_claims.py` on prod: it has no users from before Phase 4, owner 2026-12-18; the script stays for any environment that had some); (2) `nahoana-tenant-admin`'s confirmation of the route -> role table (entries marked "to confirm": `override-status`, `override-items`, `override-address`), the case rules (4.21) and the password rules (4.Q10); (3) `[idea]` hide SUPER_ADMIN accounts from a tenant ADMIN's `GET /users/list`? (not decided).
- `[missing]` Phase 6 (limits, logs, metrics) before prod: owner to confirm the default numbers (6.Q1), the alarm recipients (6.Q2), log retention (6.Q3) and prod reserved concurrency (6.Q4); apply `deploy/cloudwatch/alarms.yaml` (needs an SNS topic). Per-tenant dashboard and Lambda concurrency isolation: `docs/FUTURE_RELEASES.md`.
- `[missing]` Phase 7 (tenant lifecycle): the admin console and storefront validate key rotation (checklist in `docs/multi-tenancy/PHASE_07_TENANT_LIFECYCLE.md`).
- `[future]` Deferred Phase 7 items (PITR, restore, migration runner, API tenant creation) and adding a GSI to live shared tables: `docs/FUTURE_RELEASES.md`. Phase 8 (usage metering) moves to its own repo and Lambda: `docs/multi-tenancy/PHASE_08_USAGE_METERING.md`.
- `[missing]` Phase 9: first production tenant (go-live runbook and gate). Phase 10: Sweet Vanilla migration.
- `[missing]` **Before the first deploy to the prod function** (the complete list, state read 2026-12-14: `docs/PROD_GO_LIVE_CONFIGURATION.md`; the notes below are a summary) (same AWS account as Sweet Vanilla; deferred to Phase 9, owner 2026-12-08). Done 2026-12-08 (owner, verified read-only): handler `quart_app.handler`, runtime and sizes (3.5), `TABLE_PREFIX=nh_`, `X_API_KEY_PLATFORM`, `ORDER_LINK_TOKEN_SECRET` / `PAY_LINK_TOKEN_SECRET` (different from test's), `SES_SHARED_SENDER`, role policy (matches `deploy/iam/prod-role-policy.json`). Left:
  - **set `ENVIRONMENT=production`** on the prod function: without it the app runs as `development` (DynamoDB endpoint `http://localhost:8000`, so every request fails, and the `nh_`-only startup guard is skipped)
  - **reserved concurrency 2** on the prod function (3.5; currently none)
  - deploy: `build_lambda.sh --stage prod --func_name <prod> …` (asks for approval), then `GET /api/health`
  - create every table once (`POST /api/platform/setup-db` with the platform key and an `X-Platform-Operator` header; ~80 s, so give the client a long timeout)
  - each tenant and its keys (`scripts/provision_tenant.py --env-file .env`), then its settings (`scripts/tenant_settings.py --env-file .env … set` and `validate`); the operator user needs a prod equivalent of `deploy/iam/operator-test-policy.json` for `nh_*` (minus `nh_test_*`) only when that's needed (Phase 9)
  - a tenant with its own sender: add its SES identity to both roles' SES statement
  - (the test function is fully set up and passed the Phase 3 exit check, 2026-12-08: use it as the reference)

  - `setup-db` creates every table with all its indexes (including `CustomizationGroups`, `StockMovements`, `StockCounts`, `DeliveryDateIndex`): `scripts/add_gsi.py` is only for tables that already exist
---

## Open items carried over from sw-db-lambda

### [idea] Apply the same `client_id` ownership check to `POST /api/orders/create`
`POST /api/orders/create` now refuses an unknown `client_id` (`404`), but still trusts any existing one: an admin-supplied `client_id`
is not matched against the caller (the preorder route does, with `client_identity_matches()`). Low priority: it needs the admin key or a
staff session at MANAGER or above. The create handler has no inline client object to match against, so it would need its own design.

---

## Ideas & Roadmap

### [idea] Sales Reporting — Hourly / Daily / Monthly Email Summaries
Automated sales summary emails sent on a schedule (hourly, daily, monthly). Reports include gross sales, net sales, tax, tips, discounts, fees, top-selling items/categories, customer counts (new vs. returning), and hourly sales breakdown. Design should mirror the Square-style daily summary format.

- Multi-tenant: each tenant (market/location) configures their own report schedule, recipient list, and branding.
- Email templates must be customizable per tenant (logo, store name, color theme, language).
- Support a time-bound view parameter so the report shows progress within a window (e.g. "sales so far today as of 3 PM") — useful for mid-day check-ins.
- Triggered by a scheduled Lambda/cron job calling an internal stats endpoint; results assembled and dispatched via SES.
- Stats source: `GET /api/stats` analytics endpoints (to be extended as needed).

**Proposed implementation:**
1. **Trigger** — EventBridge (CloudWatch Events) cron rules, one per cadence (hourly/daily/monthly), invoking a new route (e.g. `POST /api/stats/reports/dispatch`) on this same Lambda. Can be invoked directly by EventBridge or through API Gateway with the standard `X-API-KEY` header.
2. **Multi-tenant fan-out** — new `ReportSchedule` model/table (`market_id`, `frequency`, `recipients[]`, `branding`, `timezone`). Handler loops over active schedules due to run, computes the window in the tenant's timezone, and pulls data via direct in-process calls into `src/handlers/flow/analytics.py` logic (not HTTP round-trips).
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

### [idea] Inbound Webhook Lambda (Square / Helcim)
Payment provider webhooks (Square, Helcim) should live in their own Lambda, isolated from the main API. A bug in webhook handling can't take down the main API, and the webhook Lambda can be deployed and tested independently.

- `POST /api/payments/webhook/square` — auto-update payment status on Square events.
- `POST /api/payments/webhook/helcim` — process Helcim transaction confirmations.
- Each webhook verifies the provider's HMAC signature before processing.
- Enqueues a status-update message to SQS rather than writing DynamoDB directly.

---

## API Ideas — Operations & Staff-Facing

### Inventory & Stock Tracking (built 2026-12-16)
Built: ledger, order sync, atomic blocking, stale-draft release, stock counts with discrepancy sign-off (`docs/INVENTORY_MANAGEMENT_REQUEST.md`, `docs/INVENTORY_STOCK_COUNT_REQUEST.md`, contract 7.39 and 7.40).
Left: `[missing]` a scheduled trigger for `POST /api/orders/release-stale-drafts`; `[missing]` write the opening count in the item's own transaction; `[idea]` per-option availability, a console stock report page, waitlist for sold-out items. Details: `docs/FUTURE_RELEASES.md`.

### Operations features (built 2026-12-18)
Built: prep queue, business hours, waitlist / restock notify, bulk order status (`docs/OPS_FEATURES_REQUEST.md`, contract V2-0.0.4). Each is behind its own tenant feature, off by default: `bulk_order_status`, `order_board`, `market_hours`, `waitlist` (`docs/TENANT_FEATURE_FLAGS_REFERENCE.md`).
Left: `[idea]` use business hours to gate order placement and the digest windows; `[missing]` e2e scenario steps for these four (Postman: `postman/nahoana-tenant-db.operations.collection.json`).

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
