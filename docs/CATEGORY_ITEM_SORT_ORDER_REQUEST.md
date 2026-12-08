# Backend request — `sort_order` on Category, Item, and reorder via bulk-update

**Audience:** whoever implements this in `sw-db-lambda`.

**Drafted:** 2026-08-12, prompted by a staff request to control the display
order of categories, the items within a category, the purchase options on
an item (added 2026-08-13, see Gap 4), and the customization groups/choices
within an item, on the storefront (`sw-ecom-lambda`, referred to as
`sw-shop-front-lambda` in earlier docs — same repo, see
`docs/PAY_BALANCE_SHOPFRONT_ROUTE_SPEC.md:1-5`). See the companion doc
`docs/STOREFRONT_SORT_ORDER_REQUEST.md` for the storefront-side proposal
that depends on this.

Companion admin-console work (this repo, `sw-admin-console`) is gated behind
a `FEATURES.SORT_ORDER_ENABLED` flag and degrades to today's behavior
(name-alpha ordering) if this backend change hasn't shipped yet — this
request is not a hard blocker for anything currently in production.

## Gap 1 — no `sort_order` on Category or Item

`Category` and `Item` objects have no display-order field today (confirmed
against `API_CONTRACT.md` §4 "Items" and §5 "Categories" — neither section
documents one, and neither is returned in any example response body).
Customization **groups and choices already have `sort_order`** (§4, lines
~1000-1341) — this request does *not* touch those; see Gap 3 below for the
one thing still needed there.

### Requested change

Add:

| Object | Field | Type | Default |
|---|---|---|---|
| `Category` | `sort_order` | integer, nullable | see Backfill note below |
| `Item` | `sort_order` | integer, nullable | see Backfill note below |

- `Item.sort_order` only needs to be meaningfully unique **within one
  `category_id`** — cross-category ordering has no defined meaning on the
  storefront (items are always browsed inside a category), so no global
  uniqueness constraint is needed.
- `GET /api/categories/list` sorts ascending by `sort_order`, with today's
  existing order (name-alpha) as the tiebreak when `sort_order` is
  `null`/equal — this is what keeps day-one behavior unchanged for any
  category that hasn't been explicitly reordered yet.
- `GET /api/items/list`, `GET /api/items/list/category/{{category_id}}`,
  and `GET /api/items/list?include_options=true...` (used by
  `sw-admin-console`'s `ItemController.listWithOptions`) all apply the same
  ascending-`sort_order`-with-name-alpha-tiebreak rule, scoped per
  `category_id` where relevant.

## Gap 2 — no reorder mechanism; please reuse the existing bulk-update endpoints

`sw-db-lambda` already exposes `PUT /api/categories/bulk-update` and
`PUT /api/items/bulk-update` (documented in `sw-admin-console`'s
`src/config/routes.js:63-72,100-109` as `CATEGORY.BULK_UPDATE` /
`ITEM.BULK_UPDATE`) — currently unused by any `sw-admin-console` controller.

### Requested change

Confirm (or relax, if not already true) that these two endpoints accept a
**partial-field array update**:

```
PUT /api/categories/bulk-update
[{ "category_id": "...", "sort_order": 2 }, { "category_id": "...", "sort_order": 0 }, ...]
```

```
PUT /api/items/bulk-update
[{ "item_id": "...", "sort_order": 1 }, ...]
```

i.e. only the fields present in each object are updated — `name`,
`description`, `status`, etc. are left untouched if omitted, not reset to a
default or rejected as missing-required-field. This is the intended
drag-and-drop reorder mechanism: on every drop, the admin UI recomputes
`sort_order` for the affected rows as their new array index and sends just
`{id, sort_order}` pairs. Re-requiring every other field on every reorder
would be wasteful and risks clobbering a concurrent edit to an unrelated
field made by another staff member mid-drag.

No new endpoint is being requested — this is confirm-or-relax against what
already exists.

## Gap 3 — customization group/choice ordering isn't guaranteed on read

`sort_order` already exists on customization groups and choices
(`API_CONTRACT.md` create/update/bulk-update endpoints, ~lines 1270-1341).
The gap is entirely on the *read* side and, separately, a wiring gap in
`sw-admin-console` (already tracked internally, not part of this request).

### Requested change

Confirm that `GET /api/items/{{item_id}}/customization-groups` returns
groups sorted ascending by `sort_order`, and that the `choices` array
nested in each group is likewise sorted ascending by `sort_order`. If this
isn't already guaranteed, please add it — no schema change needed, this is
purely a response-ordering guarantee.

## Gap 4 — no `sort_order` on `ItemOption` (added 2026-08-13, scope extension)

Originally out of scope (see the old "Not requested" note below, now superseded)
— staff also need to control the display order of an item's own purchase
options (`item.options[]` — size/price variants, e.g. an item with options
`a1`, `a2`, `a3` shown to customers as `a2`, `a3`, `a1`). This is a
**different object** from the customization groups/choices in Gap 3 — see
`API_CONTRACT.md` §4 "Option object fields" (no `sort_order` there today).

### Requested change

Add `ItemOption.sort_order` (integer, nullable), same shape and same
backfill/append-to-end rule as `Item.sort_order` above, scoped within one
`item_id` (an option's order only matters among its own item's other
options — no cross-item meaning).

Reorder mechanism: `sw-admin-console` already resubmits an item's entire
`options[]` array on every item edit save (`PUT /api/items/update/<item_id>`
— confirmed against `ItemController.edit()`, which spreads the full,
already-unflattened `options` array from the edit form into the update
payload regardless of what else changed). No new endpoint needed — just
accept and persist `sort_order` per option object within that existing
write path (and within `POST /create`'s inline `options[]`, and
`PUT /update-item-option/<item_id>`, for parity with how the other option
fields are already accepted in all three places per the `3.2` revision-log
entry).

`GET /id/<item_id>` and every other endpoint that returns an `options[]`
array on an Item should return it sorted ascending by `sort_order` (name
as the tiebreak for `null`/equal, same convention as everywhere else in
this doc).

## Backfill / migration note

Existing `Category`/`Item` rows have no `sort_order`. Two asks:

1. **Backfill, don't leave blank.** Set `sort_order` on existing rows to
   preserve today's apparent order — e.g. rank by current name-alpha order
   per scope (globally for categories, per-`category_id` for items), or by
   `created_at` if that's simpler on your side. The goal is that the first
   deploy of this change causes **zero visible reordering** on the
   storefront; only a subsequent explicit staff reorder should change
   anything.
2. **New rows append to the end, not to `0`.** On create, default
   `sort_order` to `max(sort_order in scope) + 1`, not `0` — otherwise every
   newly created category/item would jump to the front of the list, which
   is very unlikely to be what staff want from "I just added a new item."

## Not requested

- No new bulk-reorder endpoint — see Gap 2, this reuses what already
  exists.
- No change to `GET /api/items/list/category/{{category_id}}`'s existing
  filter semantics beyond the sort order itself.

## Acceptance check

Given category `Cakes` (`category_id: C1`) containing items `A` (currently
`sort_order: null`, name "Apple Tart"), `B` (`sort_order: null`, name
"Banana Loaf"):

- `GET /api/items/list/category/C1` today (unordered) → order undefined.
  After this change, with no explicit reorder yet → `A` before `B`
  (name-alpha tiebreak, since both have `null`/backfilled-equal
  `sort_order`).
- Staff drags `B` above `A` in the admin UI →
  `PUT /api/items/bulk-update [{item_id: B, sort_order: 0}, {item_id: A, sort_order: 1}]`
  → subsequent `GET /api/items/list/category/C1` → `B` before `A`.
- Staff creates new item `C` in `Cakes` with no `sort_order` specified →
  backend assigns `sort_order: 2` (append-to-end, not `0`) →
  `GET /api/items/list/category/C1` → `B`, `A`, `C`.
- `GET /api/items/{{item_id}}/customization-groups` for an item with two
  groups (`sort_order: 1` and `sort_order: 0`) → returned in the order
  `[group(sort_order:0), group(sort_order:1)]`, each with its `choices`
  array likewise sorted ascending.
- Item `D` has options `a1`, `a2`, `a3` (in that creation order, all
  `sort_order: null`) → `GET /id/D` today → `options` returned in whatever
  order they were stored. Staff reorders to `a2`, `a3`, `a1` via the admin
  UI, which resubmits the full `options[]` array with
  `sort_order: 0, 1, 2` on `a2, a3, a1` respectively through the existing
  `PUT /update/D` path → subsequent `GET /id/D` → `options` returned as
  `[a2, a3, a1]`.

## Resolution

Implemented as requested, on branch `feature/category-item-sort-order`:

- **Gap 1** — nullable `sort_order` (int) added to `Category`
  (`src/models/category.py`) and `Item` (`src/models/item.py`), round-tripped
  through `to_dict()`/`from_dict()`. `GET /api/categories/list`,
  `GET /api/items/list`, and `GET /api/items/list/category/<category_id>`
  now always sort ascending by `sort_order` with a name-alpha tiebreak
  (`_category_sort_key`/`_item_sort_key` in the respective handler files).
  Because sort_order ordering must hold across pages — not just within
  one — and neither `list_page`/`list_page_by_gsi` support server-side
  ordering, all three endpoints now always run the full-scan-then-sort
  offset-cursor path (previously used only when `q`/`status` filters were
  present); the DynamoDB-paginated "fast path" was dropped for these three
  endpoints specifically. `GET /api/items/list/category/<category_id>`
  switched from `ItemDAO.list_page_by_gsi("CategoryIndex", ...)` to
  `ItemDAO.find_by_attribute("category_id", ...)` for the same reason.
  `null` `sort_order` values sort after any row with an explicit value
  (relevant only pre-backfill).
- **Gap 2** — confirmed, not relaxed: `PUT /api/categories/bulk-update` and
  `PUT /api/items/bulk-update` were already genuine partial-field updates
  (`setattr` per provided key, `category_id`/`item_id` excluded). No handler
  change needed there.
- **Gap 3** — `GET /api/items/<item_id>/customization-groups` now sorts
  groups ascending by `sort_order`, and each group's `choices` array
  ascending by `sort_order`, before serializing. Write side already stored
  the field correctly.
- **Gap 4** — nullable `sort_order` added to `ItemOption`
  (`src/models/item.py`), scoped within one `item_id`. Accepted on
  `POST /api/items/create` (inline `options[]`),
  `POST /api/items/create-item-option`,
  `PUT /api/items/update-item-option/<item_id>`, and
  `PUT /api/items/update/<item_id>` (the latter needed no code change — it
  already naively `setattr`s whatever `options[]` array is sent, so a
  `sort_order` field per entry already round-trips). New options with an
  omitted `sort_order` default to append-to-end
  (`_assign_option_append_sort_order()` for whole-item create,
  `_assign_new_option_sort_order()` for `_create_item_cmp`'s add-options
  path, an inline running counter in `_update_item_cmp`'s upsert path).
  `Item.to_dict()` now sorts `options[]` ascending by `sort_order`
  (`Item._sorted_options()`, name-alpha tiebreak) unconditionally, so every
  endpoint that returns an Item — not just `GET /id/<item_id>` — reflects
  the order, matching the request.
- **Backfill** — `scripts/backfill_sort_order.py`, a one-off script reusing
  `CategoryDAO`/`ItemDAO`, assigns `sort_order` to any existing
  category/item/option row that doesn't have one, ranked by name-alpha
  (globally for categories, per `category_id` for items, per `item_id` for
  options) — idempotent, safe to re-run. Must be run once against each
  environment (local + prod) after deploy.
- **Append-to-end on create** — `POST /api/categories/create` /
  `POST /api/items/create` (and their bulk-create counterparts) default an
  omitted `sort_order` to `max(sort_order in scope) + 1` (`0` if the scope
  is empty), never `0` outright. Scope is global for categories, per
  `category_id` for items, per `item_id` for options.
- One correction against this doc's assumptions: `GET /api/items/list`
  does not have (and never had) an `include_options=true` query param in
  this codebase — the sort_order rule was applied to the endpoint as it
  actually exists today. If `sw-admin-console`'s `ItemController.listWithOptions`
  depends on that param, it's a separate, pre-existing gap not introduced
  by this change.

Documented in `API_CONTRACT.md` (v5.4, v5.5) and synced to
`sw-admin-console`/`sw-shop-front-lambda`. Branch
`feature/category-item-sort-order`.
