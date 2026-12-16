# Inventory management: integration guide for the admin console and the shop front

Contract revision **7.39** (`API_CONTRACT.md` section 17 and the items notes). Decisions and rules: `docs/INVENTORY_MANAGEMENT_REQUEST.md`.
Nothing here is breaking: with the tenant feature off, only `is_available` (new, defaults to true) is visible.

Part A is for the admin console, Part B for the shop front.

## Is the feature on for this tenant?

`GET /api/tenants/current` (settings) shows `features.inventory`. Stock UI must be hidden when it is `false`; every stock route answers
`403 FEATURE_DISABLED` then. Related settings (`settings.inventory`): `block_on_insufficient_stock`, `low_stock_alerts`, `alert_email`,
`low_stock_threshold_default` (use it to pre-fill the threshold field when tracking is turned on; the server never applies it by itself).

---

# Part A: admin console

## 1. Item form: tracking an option

Each option now has `track_inventory`, `quantity_on_hand` (read-only), `low_stock_threshold`.

- **Turning tracking on** (`PUT /api/items/update/<id>` with the whole `options[]`, as the form already does, or `POST /api/items/create`): send on that option
  `track_inventory: true` and **`initial_quantity`** (0 or more), the opening stock count. Make the field mandatory in the form when the box is ticked.
  Without it the API answers `400`. The response shows `quantity_on_hand` equal to it.
- **Do not edit the count in the form.** Show `quantity_on_hand` read-only; send it back unchanged if the form echoes the option (accepted); a different
  value is `400`. Changing the count means recording a movement (below).
- **Turning tracking off** clears the count; the history stays. Turning it on again needs a new opening count.
- `low_stock_threshold` (whole number or empty): alert at or below this. Empty = no alert for the option.

## 2. Recording a movement (the "Record Stock Movement" modal)

`POST /api/items/<item_id>/options/<option_id>/stock-movements` (MANAGER):

| Type | delta | reason |
|---|---|---|
| `restock` | positive | optional |
| `lost`, `damaged`, `expired` | negative | **required** |
| `adjustment` (stock-take correction) | either sign | **required** |

The modal asks for a type and a quantity; turn a quantity into a signed `delta` in the console (out types negative). `sale` and `return` are not accepted: orders write them.
Response `201`: `{ movement, quantity_on_hand, low_stock_alert_triggered }`. Show the new count from the response; no second read. When
`low_stock_alert_triggered` is true you may show a toast; the API has already emailed when the tenant turned `low_stock_alerts` on, so the console sends **no** email itself.
Errors: `400` (sign, zero, missing reason), `404` (unknown item or option), `422` (the option is not tracked), `403` (feature off).

## 3. Showing stock

- **Item view:** on-hand badge from the option; "Stock History" table from `GET /api/items/<item_id>/options/<option_id>/stock-movements?limit=&cursor=` (newest first;
  columns: `created_at`, `movement_type`, `delta`, `resulting_balance`, `reason`, who = `user_id` or the order `order_id`; `user_id` is the staff user's id, or `api-key`).
- **Items list badge and dashboard card:** `GET /api/items/low-stock` returns `[ { item_id, item_name, option_id, option_name, quantity_on_hand, low_stock_threshold } ]`,
  worst first. Its length is the card's number. It is a point-in-time list, not a history.
- **Report page:** `GET /api/inventory/stock-movements/list?from=&to=&movement_type=&item_id=&option_id=&limit=&cursor=` spans every item (dates inclusive, ISO). The aggregation
  (movements by type, loss by reason, net by item) and the CSV are console work built on this list.
- Counts can be **negative** when the tenant warns instead of blocking; show them as they are, with a "oversold" hint.

## 4. The Available / Unavailable switch

`is_available` on the item (`PUT /api/items/update/<id>` `{ "is_available": false }`); one click, no reason. **Not behind the feature flag.** It is not a soft delete: the item
stays fully editable. `?available=true|false` filters item lists (separate from `?front_visible=`). Order screens should hide or grey out unavailable items.

## 5. Orders

- Stock moves by itself: creating or editing an order takes or returns stock, cancelling gives it all back. **The console must not call any stock route for an order.**
- Two new order errors to show: `422 ITEM_UNAVAILABLE` (an item with `is_available: false` was added; a line the order already holds is fine) and, only for tenants that block,
  `409 INSUFFICIENT_STOCK` with `data.short: [ { item_id, option_id, option_name, requested_more, on_hand } ]`: list what is short and let the user reduce the quantity.
- Draft orders hold stock like any other. An abandoned draft keeps its stock until cancelled or until `POST /api/orders/release-stale-drafts` `{older_than_days?, dry_run?}` (MANAGER) cancels the ones untouched for `inventory.draft_hold_days`; offer it as a button (use `dry_run: true` first to show the list). Nothing calls it automatically.
- **Stock counts** (`/api/inventory/counts`, see `docs/INVENTORY_STOCK_COUNT_REQUEST.md`): `POST /create` `{counted_at?, note?, lines: [{item_id, option_id, counted}]}` records who counted and when; the answer shows `expected`, `counted` and `variance` per line and `status: open` while a difference is undecided. Counting changes no stock. `POST /resolve/<count_id>` `{resolutions: [{item_id, option_id, decision, note}]}` signs a difference off and needs a **signed-in staff user** (MANAGER+, not the admin key; with `count_signoff_by_other` a different person than the counter). Short decisions: `write_off`, `lost`, `damaged`, `expired`, `theft`; over: `found`, `unrecorded_restock`; either: `count_error` (no stock change). Show only the decisions that fit the sign of the variance; the API refuses the others with `400`.

---

# Part B: shop front

- Item reads now carry `is_available` and, per option, `track_inventory`, `quantity_on_hand`, `low_stock_threshold`. Show a **"sold out" badge** instead of hiding an item whose
  `is_available` is false, and disable its add-to-cart. For a tracked option you may show `quantity_on_hand <= 0` as sold out and, if you wish, "only N left". Do not rely on the
  count as a guarantee: a tenant may let stock go negative. (For a tenant that blocks, the refusal is atomic: two simultaneous orders for the last unit cannot both succeed.)
- Handle on order create / edit: `422` with `error_code: ITEM_UNAVAILABLE` ("this item just sold out", remove it from the cart) and `409` with `error_code: INSUFFICIENT_STOCK`
  (`data.short` says how many are left). Branch on `error_code`, not on the text.
- The storefront key cannot read the stock routes or the ledger; only the item fields above.
- `?available=true` on item lists returns only orderable items.

---

## What the console and the shop front do not need to do

No stock call per order, no email on low stock, no client-side arithmetic of the count. Everything is the server's.

## Reference

| Item | Value |
|---|---|
| Flag | `settings.features.inventory` (off by default) |
| Settings | `settings.inventory.{block_on_insufficient_stock, low_stock_alerts, alert_email, low_stock_threshold_default}` |
| New routes | `POST/GET /api/items/<id>/options/<id>/stock-movements`, `GET /api/items/low-stock`, `GET /api/inventory/stock-movements/list`, `/id/<id>` |
| New fields | option: `track_inventory`, `quantity_on_hand`, `low_stock_threshold`, input-only `initial_quantity`; item: `is_available` |
| New errors | `ITEM_UNAVAILABLE` (422), `INSUFFICIENT_STOCK` (409), `FEATURE_DISABLED` (403) |
| New table | `StockMovements` (run `POST /api/platform/setup-db` on each environment before deploying) |
| Metrics | `LowStockCrossed`, `InventorySyncFailed` |
