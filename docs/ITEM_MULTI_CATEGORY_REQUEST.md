# Item Multi-Category Support — Request

**Status (2026-12-16): built in `nahoana-tenant-db`** (contract 7.34, `tests/test_item_multi_category.py`). **Deviation from the design below, on purpose:** no `ItemCategoryLinks` join table. This repo's item lists are already read as the tenant's cached list plus a Python sort (the lookup is not an indexed query any more, so the join table's promised speed-up does not apply), and a table would need its own audit, purge and cache handling. Instead the item stores `category_id` + `sort_order` (the primary, unchanged, still behind `CategoryIndex`) and a typed list `extra_categories: [ItemCategory(category_id, sort_order)]` (`src/models/item.py`), saved in the same write as the item. `Item.category_ids` (primary first) and `Item.position_in(category_id)` are the one way to read membership; `item_logic.items_of(category_id)` lists a category's items. `category_ids` is accepted on create and update (the primary stays when still listed; new categories are appended to the end of their own order); `PUT /update/category` takes `category_ids` + `action`; a category's list shows each item at its position in that category; `category`-scope discounts match any of the item's categories; purge is refused while an item is an extra member. Gated by the tenant feature `multi_category` (default off; contract 7.35): off, a second category is refused with `403 FEATURE_DISABLED`. No migration (no tenant has data to move). The request text below is kept as written.

## Request

Allow a single `Item` to belong to more than one `Category`. Today
`Item.category_id` is a single scalar — an item can only ever live in one
category at a time.

## Gap found

- `Item.category_id` (`src/models/item.py:217,228,266,321,370`) is a plain
  string attribute and also the HASH key of the `CategoryIndex` GSI.
  **`CategoryIndex` is dead code today** — nothing in the codebase queries
  it. Every category lookup instead goes through
  `ItemDAO.find_by_attribute("category_id", ...)`
  (`src/dao/base_dao.py` → `scan_by_attribute` in
  `src/services/dynamodb_service.py:146-163`), a full table `Scan` with an
  `Attr(...).eq()`/`.is_in()` filter.
- `sort_order` on `Item` (`item.py:279,336,393-397`) is documented in
  `docs/CATEGORY_ITEM_SORT_ORDER_REQUEST.md` as "only meaningful within one
  `category_id`" — i.e. ordering is implicitly scoped to the item's single
  category. There is no way today to give an item an independent position
  within each of several categories.
- `OrderLogic.apply_line_discount`'s `DiscountScope.CATEGORY` case
  (`src/business_logic/order_logic.py:340-343`) does a scalar equality check
  (`line.get("category_id") == discount.category_id`), assuming one category
  per line.
- `_next_item_sort_order` (`src/handlers/item_management.py:35-43`) computes
  append-to-end sort order by scanning all items with one `category_id`.
- `PUT /api/items/update/category` (`update_item_categories`,
  `item_management.py:293-317`) hard-overwrites `item.category_id` for a
  batch of items — reassignment, not multi-membership.
- `GET /api/items/list/category/<category_id>` (`list_items_by_category_id`,
  `item_management.py:739-780`) resolves items via the same single-value
  scan.

## Requested change

Introduce a normalized many-to-many relationship between `Item` and
`Category`, implemented as a new join table rather than a list attribute on
`Item`, so that category→items lookups become indexed `Query` operations
instead of scans (today's `find_by_attribute` scan is the thing a join table
actually improves — the dead `CategoryIndex` GSI never delivered this).

### New model: `ItemCategoryLinks`

`src/models/item_category_link.py`:

| Field | Type | Notes |
|---|---|---|
| `category_id` | string, HASH key | |
| `item_id` | string, RANGE key | |
| `sort_order` | nullable int | Per-`(item, category)` position — replaces `Item.sort_order`'s category role. Append-to-end default on create, same convention as today. |
| `created_at` | datetime | |

GSI `ItemIndex`: `HASH=item_id` — supports `list_by_item(item_id)` (needed
whenever an item's own category membership must be resolved: item detail
response, discount scope check, order line building).

DAO `src/dao/item_category_link_dao.py` (`ItemCategoryLinkDAO(BaseDAO)`):
`list_by_category(category_id)` (direct Query on the table's own key),
`list_by_item(item_id)` (Query via `ItemIndex`), `delete_for_item(item_id)`,
`delete_for_category(category_id)`.

### Item model

- `category_id` **stays** as a scalar field — this is the compat shim (see
  "Consumer impact" below). It continues to be written whenever a single
  category is supplied, and is derived as the first entry of `category_ids`
  when only the list form is sent.
- `Item.to_dict()` stays free of DB I/O (existing convention) — it does
  **not** grow a `category_ids` key itself. Handlers attach `category_ids`
  to the response after a separate `ItemCategoryLinkDAO.list_by_item` call,
  the same way any other cross-entity enrichment already happens in this
  codebase.
- `Item.sort_order` loses its category-scoped meaning; `_next_item_sort_order`
  moves to querying `ItemCategoryLinkDAO.list_by_category` instead of
  scanning `ItemDAO`.

### Handler changes (`src/handlers/item_management.py`)

- `create_item` / `bulk_create_items`: accept `category_ids: []` (falls back
  to `[category_id]`). After `ItemDAO.save`, create one `ItemCategoryLinks`
  row per category with an appended `sort_order`.
- `update_item_categories` (`PUT /api/items/update/category`): redesign to
  add/remove/set semantics, mirroring the existing `action`-based pattern
  already used by `update-associated-item` for `Item.related_items`:
  ```json
  { "item_ids": ["..."], "category_ids": ["..."], "action": "add" }
  ```
  `add` creates missing links; `remove` deletes matching links; `set`
  replaces the full link set per item. A legacy body with no `action` and a
  scalar `category_id` keeps today's overwrite behavior.
- `list_items_by_category_id`: replace the scan with
  `ItemCategoryLinkDAO.list_by_category` → `ItemDAO.batch_get`, sorted by
  each link's `sort_order`.
- Item detail/list responses: enrich with `category_ids` via
  `ItemCategoryLinkDAO.list_by_item`.

### Order / discount changes

- `OrderLogic.itemized_lines` (`order_logic.py:511`): populate
  `line["category_ids"]` via a batched link lookup; keep
  `line["category_id"]` for compat.
- `apply_line_discount`'s `CATEGORY` case (`order_logic.py:340-343`): change
  to `discount.category_id in (line.get("category_ids") or [line.get("category_id")])`
  — any-of-N match, mirroring the existing `ASSOCIATED_ITEMS` case.

### Migration

`scripts/migrate_item_categories_to_links.py` — one-time, idempotent: for
every item with a non-empty `category_id`, create one `ItemCategoryLinks`
row copying `category_id` + the item's existing `sort_order`. Skips items
that already have a link row.

### Consumer impact

Checked directly against both consumer repos (local checkouts):

- **`sw-admin-console`**: `src/controller/ItemController.js` (single
  category picker, `category_name` lookup by `item.category_id`,
  `new_category_id` reassign flow), `src/controller/CategoryController.js`
  (`Item.UPDATE_CATEGORY` calls with scalar `category_id`),
  `src/controller/BulkUploadController.js`,
  `src/controller/DiscountController.js`,
  `src/validators/categoryValidators.js`, `src/validators/itemValidators.js`,
  `src/views/core/order/scripts/{view_script,discount_widget,lineitem_builder}.js`,
  `src/views/public/js/app_script.js`.
- **`sw-shop-front-lambda`**: `src/controller/ItemController.js` (matches
  `item.category_id` to build category→items groupings), `src/config/routes.js`
  (`/api/items/list/category/{{category_id}}`, per-category cache key),
  `src/views/public/js/wizard.js`, plus `tests/unit/itemController.test.js`
  and `tests/integration/routes.test.js`.

Because `category_id` is kept as a derived compat value and
`GET /api/items/list/category/<id>` keeps its existing response shape,
**none of the files above need to change for this rollout to ship** — it is
additive. `IMPLEMENTATION_SPEC_ITEM_MULTI_CATEGORY.md` should be dropped into
both `sw-admin-console/docs/` and `sw-shop-front-lambda/docs/` once
implemented, describing the new `category_ids` field and the redesigned
`update/category` endpoint, so each team can adopt at their own pace.
`API_CONTRACT.md` gets a revision-history row and is copied to both repos
per the existing Documentation Sync Rule.

## Acceptance criteria

- An item can be created or updated with `category_ids: [a, b]` and appears
  in `GET /api/items/list/category/<a>` and `<b>`, each with an independently
  settable `sort_order`.
- Existing single-category items and all existing callers (admin console,
  shop front) continue to work unchanged — `category_id` is still present
  and correct in every response.
- A `category`-scope discount tied to category `b` still discounts a line for
  an item whose `category_ids` includes `b`, even if `b` isn't the item's
  "primary" (compat) `category_id`.
- `scripts/migrate_item_categories_to_links.py` is safe to run more than
  once (idempotent) and backfills every pre-existing item correctly.
