# Inventory management: request, decisions and acceptance (built 2026-12-16, contract 7.39)

Design (inherited from `sw-db-lambda`, written for a console-side implementation): `docs/new/INVENTORY_MANAGEMENT_DESIGN.md`. This repo **is** the backend,
so what that design left to the console and to "backend work outside this repo" is built here. Guide for the admin console and the storefront:
`docs/INVENTORY_MANAGEMENT_INTEGRATION_GUIDE.md`. Contract: `API_CONTRACT.md` section 17 and the items notes. Tests: `tests/test_inventory.py`,
Postman `postman/nahoana-tenant-db.inventory.collection.json`.

## Request

Staff need to track stock per sold product, know when it is low, stop selling what is gone, and reconcile the system against a physical count.
Some tenants have no use for it, so the whole subsystem sits behind a tenant feature flag.

## Gap found

No stock anywhere: an order for the last unit behaved like an order for the five-hundredth. `ItemOption.capacity` is the size of a pick-your-own box,
not stock.

## What was built

- **Flag:** `settings.features.inventory` (default `false`). Off: every stock route is `403 FEATURE_DISABLED`; tracking cannot be turned on; orders touch no
  stock. A tenant that turns it off later keeps its history and counts (nothing is deleted); the counts simply stop moving.
- **Settings** (`settings.inventory`, read only when the flag is on): `block_on_insufficient_stock` (false), `low_stock_alerts` (false), `alert_email`
  (default: `email.orders_group`, else `store.email`), `low_stock_threshold_default` (5, a pre-fill for the form that turns tracking on, never enforced).
- **Ledger:** `StockMovement` (new table `StockMovements`, indexes by option and by order), append-only, signed `delta`, `resulting_balance` per row.
  `ItemOption.quantity_on_hand` is a cache of it, written in the same transaction as the row, with the item saved only if unchanged since read (retried):
  two sales of the last unit cannot both read the old count.
- **Per option, opt-in:** `track_inventory`, `quantity_on_hand` (read-only), `low_stock_threshold`. An untracked option behaves as before.
- **Item switch:** `Item.is_available` (default true), independent of the ledger and of `is_front_visible`. Not behind the flag (design decision kept).
- **Orders:** every order write calls `inventory_logic.sync_order`, which makes the ledger equal what the order holds (sale rows, return rows for the difference,
  everything back when Canceled). Idempotent, so it is called after every save and from the refund cascade; cancelling twice returns nothing twice.
- **Routes:** manual movements and per-option history under `/api/items/<id>/options/<id>/stock-movements`; `/api/items/low-stock`; the cross-item ledger at
  `/api/inventory/stock-movements/list` and `/id/<id>`.
- **Low-stock alert:** edge-triggered on the downward crossing; `low_stock_alert_triggered` in the movement response; an email when `low_stock_alerts` is on.

## Decisions (where this differs from, or settles, the design doc)

| Question in the design | Decision |
|---|---|
| Block or warn on insufficient stock? (open item 1) | **Warn by default.** `block_on_insufficient_stock` turns on a **pre-flight** refusal (`409 INSUFFICIENT_STOCK`, shortfall in `data.short`) on order create, items edit and the admin items override. *Superseded by contract 7.40*: the refusal is now atomic (check and decrement in one conditional write, before the order is saved); see `docs/INVENTORY_STOCK_COUNT_REQUEST.md`. |
| Do `Draft` orders reserve stock? (open item 2) | **Yes**: any order, whatever its status, takes stock when it is saved, and gives it back when Canceled. An abandoned draft keeps its stock until someone cancels it or `POST /api/orders/release-stale-drafts` does (7.40; no scheduler, the console or a job calls it). |
| Opening count when tracking is turned on (open item 3) | **Enforced by the server**: `initial_quantity` (0 or more) is required on that option, else `400`. It becomes an `adjustment` movement ("Opening stock count"). |
| Every orderable item has at least one option? (open item 4) | Not assumed: a line with no `option_id` holds no stock. |
| Who may write a movement? | MANAGER and above (the standard write role); reads are VIEWER. The storefront key has no access. |
| Can the API write `sale` / `return`? | **No.** Only orders write them, so a caller cannot forge a sale. The API takes the manual types only (design allowed `order_id` in the body). |
| `user_id` of a manual movement | The staff user's id; a call with the tenant admin key records `api-key`. Exactly one of `order_id` / `user_id` is always set. |
| Failure to write stock during an order | Logged and counted (`InventorySyncFailed`), never fails or rolls back the order. A later save of the same order repairs the difference, because sync compares against the ledger. |
| Opening-count write | Written after the item is saved (a second write, not the same transaction). If it fails the option is tracked with no count (reads as 0) and the failure is logged; staff record an `adjustment`. |
| Per-option `is_available` (open item 7) | Not built: item level only. |
| Alert race (open item 6) | Two concurrent sales crossing the level together may alert twice. Accepted. |
| Operational report (design: console `RPT` page) | **Not built here.** The data is served (`/api/inventory/stock-movements/list` with dates and filters); the aggregation and CSV belong to the console. |
| Dashboard badge / items-list badge | Console work: fed by `GET /api/items/low-stock` and the option fields. |

## Acceptance criteria (all covered by `tests/test_inventory.py`)

1. Flag off: stock routes `403 FEATURE_DISABLED`, tracking refused, `is_available` still works and blocks new order lines but not a line the order already holds.
2. Tracking needs an opening count; `quantity_on_hand` cannot be set directly (the echo of the stored value is accepted); turning tracking off clears the count and keeps the history; turning it on again needs a new count.
3. Manual movements: sign and reason rules, `sale` refused, unknown option 404, untracked option 422; `resulting_balance` per row.
4. Orders: create takes stock, edits net out, cancel / override give it back once, untracked options and no-option lines untouched.
5. Blocking: off by default (the count may go negative); on, an order asking for more is `409` with the shortfall.
6. Low stock: crossing is edge-triggered and re-armed by a restock; the list route; the email only when the tenant turned alerts on.
7. Reads: history newest first and paginated; cross-item list filters and dates; storefront key refused; another tenant with the flag off is refused.

## Not covered

Per-option availability; a stock reservation expiry for abandoned drafts; reserving stock only from a given order status; units of measure and fractional stock;
stock for customization choices (the design excludes them); the console's report page and CSV; a refusal that is atomic with the order save (needs a conditional write
shared with the order record).
