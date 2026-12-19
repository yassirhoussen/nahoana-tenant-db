# Design: Inventory management (per-option stock ledger, availability toggle, low-stock alerting, and operational report)

**Status:** Backend built in this repo 2026-12-16 (contract 7.39): see `docs/INVENTORY_MANAGEMENT_REQUEST.md` for what was built and which open items below were decided. The console-side report page and CSV remain console work. (Original status: design only.) Supersedes/reconciles
`TODO.md` COM3 (`LOW-STOCK-ALERT`), COM4 (unscoped inventory stub), and
CAT2 (`OPTION-STOCK-LIMITS`) into one coherent model, and adds a new
`RPT#`-family operational report alongside the existing Revenue/Finance/
Payments/Operations report pages.
**Drafted:** 2026-11-20

## Problem

Staff have no way to track stock in/out/loss/adjustments per sold product
today. Confirmed via codebase audit:

- Each Item can carry multiple **Options** (variants — e.g. "Box of 6" vs.
  "Box of 12"), each independently priced (`option_id, name, status, price,
  price_range, capacity, sort_order`). `capacity` exists on the Option
  record today but is **never read anywhere in `OrderController.js`** — it's
  effectively dead/decorative, not an enforced stock limit.
- **Order creation and editing are a pure catalog read / price-snapshot —
  there is no stock decrement anywhere today.** `OrderController.create()`
  and `edit()` forward `orderItems[{item_id, option_id, price, quantity,
  is_taxable, customizations[]}]` straight to the backend; nothing reads or
  writes availability. An order for the last unit of something behaves
  identically to an order for the 500th.
- `sw-admin-console` is a frontend-only BFF with no database of its own — any
  real tracking requires new data model and endpoints in the backend repo
  (`sw-db-lambda`), accessed via `API_CONTRACT.md` (currently at **v5.9**;
  this design proposes extending it to **v6.0**).

Three overlapping, half-specified `TODO.md` tickets already point at this
gap, each with an incomplete model:

- **COM3** `LOW-STOCK-ALERT` — a bare `stock_warning` boolean + threshold,
  no movement history, no way to distinguish a sale from a loss.
- **COM4** — a one-line unscoped stub: *"need to implement an inventory
  management and tracking and history."*
- **CAT2** `OPTION-STOCK-LIMITS` — a parallel `weekly_limit`/`weekly_sold`
  model **computed from orders only**. This can't account for a cake
  damaged in the kitchen and never sold at all, and resets weekly with no
  audit trail of why a number is what it is.

This doc proposes a single **append-only movement ledger** per option (a
superset of all three: COM3's warning badge, CAT2's "block when exhausted"
need generalized beyond a weekly reset, and COM4's actual tracking/history),
plus an independent, zero-friction **item-level availability toggle** for
the much more common "we're out of X today" floor case that doesn't need
formal stock accounting at all, plus an **operational report** so staff can
reconcile what the ledger says against a physical stock-take.

## Decisions made

- **Ledger, not a single mutable counter.** The denormalized
  `quantity_on_hand` on an Option is a cache of `sum(delta)` over its
  ledger rows, recomputed authoritatively **server-side** on every write —
  never trusted from a client-submitted absolute number. Same
  never-store-only-always-derive precedent already used for
  `invoice.balance_due` and (per `docs/STORE_CREDIT_DESIGN.md`) the
  proposed client credit balance.
- **Scoped to Options, not Items.** Stock lives on the Option record
  (`item.options[]`), matching where price/variant data already lives.
- **Opt-in per option**, via a new `track_inventory` boolean (default
  `false`). A custom/bespoke cake has no meaningful "stock count" — forcing
  every option into tracking would mean either a fake infinite number or
  constant false low-stock noise. When `false`, the option behaves exactly
  as it does today: no ledger writes, no block, no badge.
- **Fixed movement-type enum**: `sale` (out, auto, order create/increase),
  `return` (in, auto, order cancel/decrease — reverses a prior `sale`),
  `restock` (in, manual), `lost` / `damaged` / `expired` (out, manual,
  **requires a reason**), `adjustment` (signed either way, manual, for
  stock-take corrections, **requires a reason**). This list reconciles the
  three source tickets: COM3's restock need, CAT2's "sale consumes stock"
  need generalized past a weekly reset, COM4's open-ended tracking/history.
- **Auto movements carry `order_id`; manual movements carry `user_id` —
  mutually exclusive, exactly one is always set.** Never both, never
  neither.
- **The ledger never itself blocks a negative balance.** It's an audit log
  of what happened, not an enforcement mechanism — enforcement, if any, is
  a separate pre-flight check (see Rules).
- **Two independent feature flags.** `INVENTORY_TRACKING_ENABLED` (master —
  ledger writes, UI surfaces) and `LOW_STOCK_ALERTS_ENABLED` (email layer,
  meaningless without tracking, no-ops silently if tracking is off).
- **Threshold is per-option, not global.** A nullable `low_stock_threshold`
  on the Option — an option must opt in to a threshold even when the global
  alerts flag is on. `LOW_STOCK_THRESHOLD_DEFAULT` (env.js) is purely a
  pre-filled suggestion in the "enable tracking" UI form, never an enforced
  server-side fallback — no silently-alerting option a staff member never
  configured.
- **Manual Available/Unavailable toggle, independent of the ledger.** A
  new `is_available` boolean on **Item** (default `true`), staff-settable
  instantly, for any reason, with no quantity math behind it. This is
  deliberately a *separate* mechanism from `track_inventory`/
  `quantity_on_hand` — it covers the far more common floor case ("out of
  eggs today," "oven's down," "sold out for the week") where staff need an
  instant on/off switch without doing formal stock accounting. Placed at
  the **Item** level, not per-Option, to match how staff actually talk
  about selling ("the croissant is out today," not "the box-of-12 variant
  specifically" — flagged as an open item if a tenant later needs
  per-option granularity). Distinct from the existing `is_front_visible`:
  that flag controls storefront *visibility*; `is_available` controls
  *orderability*. An item can be visible-but-unavailable (shown with a
  "sold out" badge instead of disappearing), which `is_front_visible`
  alone can't express. Ships **unconditionally**, not behind a feature
  flag — it's a plain Item field at the same tier as `is_front_visible`,
  not a subsystem toggle.

## Mechanics

### Stock decrement/restore lifecycle

- **Order create** (`OrderController.create()`, line 91): for each
  `orderItems[]` line whose resolved option has `track_inventory: true`,
  record a `sale` movement (`delta: -quantity`, `order_id` set) — after the
  order is successfully created server-side (never a phantom decrement on a
  failed create), before responding to the client. If the movement call
  itself fails, **soft-fail and log loudly** rather than roll back the
  already-created order — rolling back a cross-service create is its own
  hazard. Flagged as an open item below.
- **Order edit** (`OrderController.edit()`, line 160): diff old vs. new
  `orderItems[]` per `(item_id, option_id)`. Net positive delta → one
  additional `sale` movement; net negative → one `return` movement. A full
  item/option swap (option A removed, option B added) produces one `return`
  on A's full quantity **and** one `sale` on B's full quantity — never a
  single cross-option row (every ledger row belongs to exactly one option).
- **Order cancel** — two independent cascade points, both must restore
  stock:
  1. `OrderController.cancelOrder()` (line 510) — direct staff cancel,
     only reachable for `Draft`/`Placed`/`Confirmed` orders (pre-payment;
     later stages are blocked here and must go through the refund flow
     instead, per the existing guard at line 525/537).
  2. `PaymentController._ensureOrderCancelled()` (line 688) — the
     refund/credit cascade that lands an order on `Canceled` from a
     post-payment state.

  Both call sites issue `return` movements reversing any `sale` rows tied
  to that `order_id` not already returned (query the ledger by `order_id`,
  sum the remaining net `sale` delta, create one `return` row per option —
  this correctly handles a partial-cancel-after-partial-edit without
  double-returning).
- **No movement is ever created for customization choices** — they have no
  quantity concept today and this design does not add one. Only Item
  Options get stock.

### Low-stock detection — edge-triggered on write, not polled

No cron/polling exists for this domain and none is introduced. Every
stock-movement-create call computes the new `resulting_balance` and
compares it against `low_stock_threshold` (if set) **and the previous
balance**: an alert fires only on the **downward crossing** (previous
balance > threshold, new balance ≤ threshold) — not on every sale while
already below threshold. A `restock` that pushes the balance back above
threshold re-arms the crossing, so the next sale that re-crosses alerts
again. This is the full de-dup/cooldown mechanism — no time-based cooldown
needed.

## Data model — sw-db-lambda (new)

Framed as a request to extend `API_CONTRACT.md` to **v6.0** (current latest:
5.9, per its Revision History table), in the same voice as existing entries.

**Extend `Item`:**
```
is_available: bool = true   # manual toggle, unrelated to the ledger
```
`GET /api/items/list` / `/list/available` / `/list-with-options` should
support a parallel `?available=true|false` filter, mirroring the existing
`?front_visible=true|false` filter added in v1.5 for `is_front_visible` —
kept as a separate param rather than folded into the existing one, since
the two flags are independently settable. `PUT /api/items/update/<id>`
accepts `is_available` like any other scalar field.

**Extend `ItemOption`:**
```
track_inventory: bool = false
quantity_on_hand: int | None = None     # null when track_inventory is false; denormalized cache of the ledger sum
low_stock_threshold: int | None = None
```

**New table/model**, e.g. `src/models/inventory/stock_movement.py`:
```python
class StockMovement:
    movement_id: str            # PK
    item_id: str                 # FK, for filtering without joining through option
    option_id: str                # FK, GSI "all movements for this option" (item-view history query)
    movement_type: str             # enum: sale | restock | lost | damaged | expired | adjustment | return
    delta: int                      # signed; negative for sale/lost/damaged/expired, positive for restock/return, either sign for adjustment
    resulting_balance: int           # snapshot immediately after this row — never recomputed retroactively
    reason: str | None                 # required (400 if blank) for lost/damaged/expired/adjustment; optional free text otherwise
    order_id: str | None                # set only for sale/return; GSI "all movements for this order" (cancel-cascade query)
    user_id: str | None                  # set only for manual types — the staff member who recorded it
    created_at: datetime
```

Validation rules:
- Exactly one of `order_id`/`user_id` set — never both, never neither.
- `reason` required for `lost`/`damaged`/`expired`/`adjustment`.
- `resulting_balance = quantity_on_hand_before + delta`, computed and
  written atomically with the `ItemOption.quantity_on_hand` update in one
  backend call — no two-step window, same reasoning already applied to
  `invoice.balance_due`/the store-credit ledger design.
- Reject (`400`) if `movement_type` isn't in the enum, or if `delta`'s sign
  doesn't match the expected direction for that type (except `adjustment`,
  which may go either way).

**New endpoints:**

1. `POST /api/items/<item_id>/options/<option_id>/stock-movements` — create
   one movement. Body: `{ movement_type, delta, reason?, order_id?,
   user_id? }`. Response `201`: `{ message, data: { movement: {...},
   quantity_on_hand: <int>, low_stock_alert_triggered: <bool> } }` — the
   crossing flag is computed server-side and returned so the BFF can decide
   whether to fire a notification without a second read.
2. `GET /api/items/<item_id>/options/<option_id>/stock-movements` —
   paginated history (same cursor/limit envelope as every other `/list`
   endpoint), newest-first. Backs the item-view "Stock History" table.
3. `GET /api/items/low-stock` — bulk query: every option where
   `track_inventory=true`, `low_stock_threshold` not null, and
   `quantity_on_hand <= low_stock_threshold`. Response: `[{ item_id,
   item_name, option_id, option_name, quantity_on_hand,
   low_stock_threshold }]`. Backs both the dashboard warning card and the
   items-list badge without the BFF fanning out per item.
4. **New cross-item, cursor-paginated report endpoint**:
   `GET /api/inventory/stock-movements?from=&to=&movement_type=&item_id=&option_id=&cursor=&limit=`
   — same pagination envelope as every other `/list` endpoint, but spans
   *all* items/options in a date range (unlike endpoint 2 above, which is
   scoped to one option). This is what the operational report (below)
   walks via the BFF's existing `fetchAllPages()` helper, instead of
   fanning out one call per tracked option.
5. Extend `GET /api/items/id/<item_id>` and `/list`/`/list-with-options` —
   each option in `options[]` gains `track_inventory`, `quantity_on_hand`,
   `low_stock_threshold`.
6. Extend `PUT /api/items/update/<item_id>` — accept `track_inventory`/
   `low_stock_threshold` per option in the existing whole-`options[]`
   resubmission body. **`quantity_on_hand` is explicitly read-only via this
   endpoint** (`400` if a caller attempts to set it directly) — balance only
   ever changes through the stock-movements endpoint, so staff can't
   silently overwrite the audited count by re-saving the item form.

## sw-admin-console changes

### `src/config/env.js`
```js
FEATURES: {
    // ...
    INVENTORY_TRACKING_ENABLED: process.env.INVENTORY_TRACKING_ENABLED === 'true',
    LOW_STOCK_ALERTS_ENABLED: process.env.LOW_STOCK_ALERTS_ENABLED === 'true',
    // UI pre-fill suggestion only when staff enable tracking on an option —
    // never an enforced server-side fallback (see "Decisions made").
    LOW_STOCK_THRESHOLD_DEFAULT: parseInt(process.env.LOW_STOCK_THRESHOLD_DEFAULT || '5', 10),
    // Pre-flight courtesy check only in the BFF — not an atomic guarantee
    // without a backend-side conditional decrement (see Rules, Open Items #1).
    INVENTORY_BLOCK_ON_INSUFFICIENT_STOCK: process.env.INVENTORY_BLOCK_ON_INSUFFICIENT_STOCK === 'true',
},
MAIL: {
    // ...
    INVENTORY_GROUP: process.env.MAIL_INVENTORY_GROUP || process.env.MAIL_ORDERS_GROUP || `orders@${TENANT.DOMAIN}`,
},
```
`is_available` is **not** behind a feature flag — see "Decisions made."

### `src/config/routes.js`
```js
ITEM: {
    // ...existing entries...
    CREATE_STOCK_MOVEMENT: { METHOD: "POST", ROUTE: "/api/items/{{item_id}}/options/{{option_id}}/stock-movements" },
    LIST_STOCK_MOVEMENTS:  { METHOD: "GET",  ROUTE: "/api/items/{{item_id}}/options/{{option_id}}/stock-movements" },
    LOW_STOCK:             { METHOD: "GET",  ROUTE: "/api/items/low-stock" },
},
```

### `src/config/roles.js`
Mount the new movement-create/list/low-stock routes under the existing
`items` Express router rather than a new top-level prefix — inherits the
existing MANAGER+ write gate for free. Stock *reads* (history, low-stock
list) should be open to VIEWER, same precedent as TD4's carve-out of
`/items/list-with-options` to VIEWER+ despite `/items` itself being
Admin+. Recording a movement stays MANAGER+ only, same tier as every other
`/items` write.

### `src/services/cache.js`
Every stock-movement-create call must `invalidatePrefix('Item.')`, same as
`ItemController.edit()` already does on every item write — otherwise a
stale on-hand number can linger for up to the 120s TTL.

### New `src/services/inventory.js`
Shared helpers — `decrementForOrder(orderItems)`, `restoreForOrder(orderId)`,
`reconcileForEdit(oldItems, newItems)` — centralizing the movement-building
logic described in Mechanics, called from **both** `OrderController`
(create/edit/cancelOrder) and `PaymentController` (`_ensureOrderCancelled`).
Avoids duplicating the ledger-building logic across the two independent
cancel-cascade call sites.

### New `InventoryController.js`
Kept separate from the already-large `ItemController.js` (catalog CRUD,
options, customization groups) rather than bolted on — distinct concern
(ledger writes with reason/user validation), still mounted under the
`items` router for RBAC inheritance. Methods: `createStockMovement`,
`listStockMovements`, `lowStock`.

### `OrderController.js`
`create()` (line 91), `edit()` (line 160), `cancelOrder()` (line 510) —
wire in the new `services/inventory.js` calls per Mechanics above.

### `PaymentController.js`
`_ensureOrderCancelled()` (line 688) — wire in `restoreForOrder()`.

### UI
- **Item view/edit** — a prominent **Available/Unavailable toggle** near
  the status badge: one click, no modal, no reason required (deliberately
  lighter-weight than the ledger's "Record Stock Movement" flow). Per-option:
  `track_inventory` checkbox + `low_stock_threshold` input (shown only when
  checked); read mode: on-hand badge + a collapsible "Stock History" table
  (date, type, delta, balance, reason, who) fed by `LIST_STOCK_MOVEMENTS`; a
  "Record Stock Movement" modal (type dropdown, delta/quantity input, reason
  textarea shown conditionally per type) posting to `CREATE_STOCK_MOVEMENT`.
- **Items list** — a low-stock badge column (sourced from the `/list`
  response's per-option fields, avoiding a second fetch) **and** a
  separate "Unavailable" badge/filter, independent of the existing Status
  column.
- **Order create** (`listWithOptions`-fed catalogue) — excludes
  `is_available: false` items, or shows them disabled with a "sold out"
  label, the same way it would need to for `is_front_visible: false`.
- **Dashboard** — new low-stock KPI/warning card alongside the existing
  Row-1 cards, same `data-stat` wiring pattern, sourced from `GET
  /api/items/low-stock`'s result length.

## Operational report — plugs into the existing Reports module

The Reports area (`src/controller/ReportsController.js`,
`src/routes/reportRouter.js`, `src/services/reportAggregation.js`,
`src/services/pagination.js`, `src/views/core/reports/<category>/`, sidebar
submenu) is organized into four category pages — **Revenue**, **Finance**,
**Payments**, **Operations** — each a real route with its own
`index.html`/partials, sharing a `from`/`to` date-range filter
(`core/reports/partials/date-range-filter.html`) and `groupBy=day|month`
toggle. The new inventory report should be a **fifth category**, following
the exact same shape rather than a bolted-on page:

- **Route + page**: `GET /reports/inventory` → `ReportsController.inventory()`
  → `res.render('core/reports/inventory/index.html', this._defaultRange(req))`
  — same pattern as `finance()`/`payments()`/`operations()`.
- **Data endpoint**: `GET /reports/inventory-data` →
  `ReportsController.inventoryData()`, naming matched to the existing
  `financeData()`/`/finance-data` precedent (not reusing the generic
  `/data` endpoint, since inventory's data shape — movements, not
  invoices/orders — is unrelated to what `data()` already fetches).
  Validates `from`/`to`/`groupBy` via the existing `_parseRange()`, then:
  ```js
  async inventoryData(req, res) {
      const { from, to, error } = this._parseRange(req.query);
      if (error) return this.handleError(res, 400, error);
      const groupBy = req.query.groupBy === 'month' ? 'month' : 'day';

      const [movementResult, catalog] = await Promise.all([
          this._fetchAllStockMovements(from, to),
          this._fetchItemCatalog(),   // already exists on ReportsController
      ]);

      return res.status(200).json({
          period: { from, to, groupBy },
          movements_by_type: aggregateMovementsByType(movementResult.items, groupBy),
          loss_by_reason: aggregateLossByReason(movementResult.items, catalog),
          net_by_item: aggregateNetMovementByItem(movementResult.items, catalog),
          truncated: movementResult.truncated,
      });
  }

  // New fetch helper, mirrors _fetchAllInvoices/_fetchAllDeliveryOrders —
  // walks the new cross-item stock-movements endpoint via fetchAllPages().
  _fetchAllStockMovements(from, to) {
      return fetchAllPages(cursor => {
          const params = new URLSearchParams();
          params.set('limit', String(config.REPORTS.FETCH_LIMIT));
          params.set('from', from);
          params.set('to', to);
          if (cursor) params.set('cursor', cursor);
          return `${this.apiBaseUrl}/api/inventory/stock-movements?${params.toString()}`;
      });
  }
  ```
- **New aggregators in `src/services/reportAggregation.js`** (pure,
  backend-call-free, same style as the existing ones):
  - `aggregateMovementsByType(movements, groupBy)` — period × movement_type
    matrix, built directly on top of the existing generic
    `aggregateMatrix()` helper (`keyField: 'movement_type'`, amount =
    `Math.abs(delta)`) — zero new matrix-bucketing logic needed.
  - `aggregateLossByReason(movements, catalog)` — totals for
    `lost`/`damaged`/`expired` grouped by `reason` and by item/option,
    surfacing where shrinkage concentrates.
  - `aggregateNetMovementByItem(movements, catalog)` — per item/option net
    delta over the range (sold out vs. restocked in vs. lost), same row
    shape convention as the existing `aggregateItemPopularity()`.
- **Page** (`src/views/core/reports/inventory/index.html` +
  `src/views/public/js/reports-inventory.js`, loaded the same way
  `reports-operations.js` is): extends `default_layout/index.html`,
  includes the shared `date-range-filter.html` partial, then three
  sections/partials — a movement-type summary (bar chart + table, mirroring
  `reports-operations.js`'s `renderDelivery()` pattern), a loss & damage
  breakdown table (reason × item), and a **current, non-date-ranged**
  low-stock snapshot table pulling `GET /api/items/low-stock` directly
  (explicitly a point-in-time view, not a historical one — same
  distinction the dashboard's low-stock card has).
- **CSV export**: `GET /reports/inventory.csv` →
  `ReportsController.inventoryCsv()`, same header-array/`escape()`/
  `Content-Disposition` convention as the existing `paymentsCsv()`.
  Columns: `movement_id, item_name, option_name, movement_type, delta,
  resulting_balance, reason, order_id, user_id, created_at`. For staff who
  need to reconcile the ledger against a physical stock-take in a
  spreadsheet.
- **`src/routes/reportRouter.js`** — two new routes:
  ```js
  router.get('/inventory', reportsController.inventory);
  router.get('/inventory-data', reportsController.inventoryData);
  router.get('/inventory.csv', reportsController.inventoryCsv);
  ```
- **Sidebar** (`core/dashboard/includes/sidebar.html`) — add a fifth entry
  to the Reports submenu array, alongside Revenue/Finance/Payments/
  Operations:
  ```nunjucks
  {'name': 'Inventory', 'url': '/reports/inventory', 'icon': 'fa-solid fa-boxes-stacked'}
  ```
- Joins the existing `RPT#` ticket family in `TODO.md` (which already
  covers RPT1 payments CSV, RPT4 payment-method breakdown, RPT8 item
  popularity) as the next number in that sequence, rather than being a
  separate inventory-only ticket — same page family, same date-range/
  groupBy UI, same CSV convention, just a new data source.

## Rules

1. **Warn, don't hard-block, by default**
   (`INVENTORY_BLOCK_ON_INSUFFICIENT_STOCK` default `false`). Hard-blocking
   at the BFF is inherently race-prone — two staff members creating orders
   for the last 2 units simultaneously have no transaction/lock between the
   two HTTP calls; only the backend (via an atomic conditional decrement)
   could do this safely, and that's backend work outside this repo's
   control today. **Any "block" toggled on in the BFF is a courtesy UI
   check only, not a guarantee** — must be labeled as such to staff, no
   false sense of safety. See Open Items #1.
2. **Enabling tracking requires an initial seed count.** Flipping
   `track_inventory` from false→true leaves `quantity_on_hand` null;
   nothing stops staff enabling it and immediately hitting phantom
   "0 in stock" behavior. The BFF-side UI should force an initial stock-take
   entry at the moment tracking is enabled — a mandatory first `adjustment`
   movement with `delta` = the starting count.
3. **Edits always net out via delta — ledger rows are never deleted or
   rewritten.** An order edit nets to exactly the right `sale`/`return`
   delta (see Mechanics); history stays append-only and auditable.
4. **`is_available` is a pure staff judgment call — zero validation, no
   reason required.** Unlike the ledger's `lost`/`damaged`/`expired` types,
   flipping availability off doesn't write a ledger row at all; it's a
   visibility/orderability gate, not an inventory event. Setting
   `is_available: false` must still allow full viewing/editing of the item
   — it is not a soft-delete, only a block on new orders including it.
5. **Customization choices are explicitly out of scope** — no quantity
   concept is added there; only Item Options carry stock.
6. **Open question: should `Draft` orders reserve stock at all?**
   `OrderController.create()` is the only reliable hook point that exists
   today regardless of the order's landing status — decrementing at
   creation matches that baseline, but if Draft orders are often abandoned,
   this risks phantom reservations with no cleanup job. Flagged in Open
   Items below rather than resolved here.

## Notifications

- **Dashboard badge** — tied to `INVENTORY_TRACKING_ENABLED`, not the
  separate alerts flag. A visual badge on a page staff already loaded isn't
  "spam" the way an email is, so it doesn't need the extra opt-in.
- **Email**, via the existing `mailer.js`/`MAIL.*` pattern — recipient is a
  **new** `MAIL_INVENTORY_GROUP` (falls back to `MAIL.ORDERS_GROUP`, same
  fallback-chain style as other `MAIL.*` keys), not a reuse of
  `PREP_GROUP`/`ORDERS_GROUP` directly — inventory/restocking is a distinct
  responsibility from order prep or the order desk, and a tenant may want
  it routed to e.g. a kitchen-manager mailbox.
- **Trigger**: fired from the stock-movement-create response's
  `low_stock_alert_triggered` flag (computed server-side per the
  edge-triggered crossing logic in Mechanics) — the BFF's movement-create
  handler checks the flag and fires one fire-and-forget email, matching the
  existing fire-and-forget order-confirmation email pattern already in the
  codebase.
- **De-dup/cooldown**: fully covered by the edge-triggered crossing design
  — no time-based cooldown needed since it's state-transition-triggered,
  not periodic. Accepted v1 limitation: two concurrent sales both reading
  "previous balance > threshold" before either writes could theoretically
  double-fire a notification — acceptable for v1, same class of race as
  Rule #1's enforcement caveat.

## Open items before implementation

1. Block-vs-warn enforcement is BFF-only without a true atomic backend
   guard — needs a backend-side conditional decrement to be fully safe
   (own line item for `sw-db-lambda`).
2. Should `Draft` orders reserve stock (decrement) or only `Placed`+?
3. Mechanism for the mandatory initial seed `adjustment` when tracking is
   newly enabled on an existing option — enforced client-side only, or
   also validated server-side?
4. Confirm every orderable Item always has ≥1 Option in the current schema
   (affects whether an item with no options needs separate handling).
5. `MAIL_INVENTORY_GROUP` vs. reusing an existing mail group — a product
   decision, not just an engineering default.
6. Concurrent-crossing double-notification race — acceptable for v1, or
   needs a lock?
7. Whether an `is_available` toggle needs to exist per-Option as well as
   per-Item, if a tenant's catalogue has variants that go in/out of stock
   independently of each other.
8. Whether the inventory report CSV needs its own row cap/warning, same as
   `data()`'s existing `truncated` flag, for very large date ranges.

## Feature flag

| Flag | Default | Scope |
|---|---|---|
| `INVENTORY_TRACKING_ENABLED` | `false` | Master switch — ledger writes, stock UI surfaces |
| `LOW_STOCK_ALERTS_ENABLED` | `false` | Email notifications only (dashboard badge is tied to tracking, not this flag) |
| `LOW_STOCK_THRESHOLD_DEFAULT` | `5` | UI pre-fill suggestion only, never enforced server-side |
| `INVENTORY_BLOCK_ON_INSUFFICIENT_STOCK` | `false` | BFF pre-flight courtesy check only — not atomic/safe, see Open Items #1 |

`is_available` has no flag — it ships unconditionally (see Decisions made).

## Reconciling TODO.md

Propose these exact edits to `TODO.md`:

- Replace COM4's one-line stub (line 654) with a real ticket:
  ```
  ### COM4. `INVENTORY-MANAGEMENT` — Per-option stock ledger, availability toggle, low-stock alerting _(large, see docs/INVENTORY_MANAGEMENT_DESIGN.md)_
  ```
- Strike through COM3 (line 643) and CAT2 (line 720) with a fold-in note,
  matching the existing `~~CAT3~~`/`~~CAT4~~` convention:
  ```
  ~~COM3. LOW-STOCK-ALERT~~ — folded into COM4, see docs/INVENTORY_MANAGEMENT_DESIGN.md
  ~~CAT2. OPTION-STOCK-LIMITS~~ — folded into COM4, see docs/INVENTORY_MANAGEMENT_DESIGN.md
  ```
- Add a new entry to the `RPT#` family (alongside RPT1/RPT4/RPT8) for the
  operational report, pointing at the same design doc.
