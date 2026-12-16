# Inventory: stock counts, atomic stock guard, stale-draft release

Follow-up to `docs/INVENTORY_MANAGEMENT_REQUEST.md` (contract 7.39). Contract 7.40. All behind the tenant feature `features.inventory`.

## 1. Request

1. Abandoned Draft orders must stop holding stock; and "block on insufficient stock" must not be a pre-check that two simultaneous orders for the last unit can both pass.
2. With the inventory flag off, `is_available` is the only availability rule (and with it on, `is_available: false` still wins).
3. A ledger of physical counts: how many of each item, **who** counted, **when**. Every discrepancy is counted and **signed off** with a decision: write-off, lost, damaged, expired, theft and so on.
4. Explain why the opening count is written after the item save.

## 2. Atomic stock guard

**Gap.** `check_stock` read the counts, then the order was saved and the stock written afterwards. Two orders for the last unit could both read "1 on hand".

**Change.** With `inventory.block_on_insufficient_stock` on, order create and the three item-changing updates call `inventory_logic.reserve(order, previous)` **before** the order is saved. It runs the friendly pre-check (to name every short line), then writes the sale movements with `record(..., enforce_block=True)`: the on-hand figure is checked and decremented in the *same conditional write* that saves it (`save_if_unchanged` on the item's `updated_at`), so exactly one of two racing orders wins; the loser retries, sees 0 and is `409 INSUFFICIENT_STOCK`. If the order save then fails, `release()` returns what was reserved. With blocking off nothing changes (post-save `sync_order`).

Acceptance: the second order for the last unit is `409` with `data.short`; the count is 0 not -1; a failed save leaves the count as it was.

## 3. `is_available` and the flag

`Item.is_available` is not behind the flag. Flag **off**: it is the only rule (an order line for an `is_available: false` item is `422 ITEM_UNAVAILABLE`). Flag **on**: stock is an *additional* rule; `is_available: false` still wins, and a restock never switches it back on. Written up with the other flag rules in `docs/TENANT_FEATURE_FLAGS_REFERENCE.md`.

## 4. Stale-draft release

`POST /api/orders/release-stale-drafts` `{older_than_days?, dry_run?}` (MANAGER). Cancels Draft orders not touched (`updated_at`) for more than `older_than_days` (default `inventory.draft_hold_days`, 7) **that hold tracked stock**; cancelling returns the stock through the normal order sync. Drafts holding nothing, and every non-Draft order, are never touched. `dry_run` lists only. No scheduler in this API: the admin console button or a scheduled job calls it (a scheduled trigger is in `docs/FUTURE_RELEASES.md`). Metric `StaleDraftsReleased`.

## 5. Stock counts

Table `StockCounts` (key `count_id`; run setup-db). A count has typed lines (`StockCountLine`): `expected` (system figure at the moment of counting), `counted`, `variance`, `decision`, `decision_note`, `resolved_by`, `resolved_at`, `movement_id`.

- **Who / when.** `counted_by` (staff user id, or `api-key`), `counted_at` (client may send the real time of counting, never in the future), `created_at` (when entered).
- **Counting changes nothing.** A count only records; no stock moves.
- **Sign-off.** Each variance needs a decision from a signed-in staff user (MANAGER+; an API key cannot, the record must say who). Short: `write_off`, `lost`, `damaged`, `expired`, `theft`. Over: `found`, `unrecorded_restock`. Either: `count_error` (no movement). A note is required. With `inventory.count_signoff_by_other` the signer must differ from the counter.
- **The movement is the variance**, not "set to the counted figure", so sales between counting and sign-off survive. It is written with the count's line update and its audit event in one transaction (`record(..., with_movement=...)`), so a decision either fully happens or not at all; a lost race on the count is retried, an already-signed line is `409`. Movements carry `count_id`. New movement types `write_off`, `theft`.
- A count is `open` until every variance has a decision, then `closed`. Zero-variance lines need none.
- Audit events `stock_count_recorded`, `stock_count_resolved`.

Acceptance: see `tests/test_stock_count.py`.

## 6. Opening counts are a second write (explanation)

Turning tracking on needs an opening quantity (`initial_quantity`). The item itself is saved by the shared audited-save in `BaseHandler`; the opening `adjustment` movement needs the stored option, so it is written right after (`flush_seeds`). It is therefore not in the item's transaction. If the second write fails the option is tracked with `quantity_on_hand` unset (reads as 0), the failure is logged, counted in `InventorySyncFailed`, and staff record an adjustment. It can be made atomic by passing the seed movement as an extra op of the audited save; not done because it needs a hook in the shared save path. Listed in `docs/FUTURE_RELEASES.md`.
