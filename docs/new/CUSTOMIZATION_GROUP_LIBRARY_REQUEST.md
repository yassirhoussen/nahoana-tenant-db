# Shared Customization Group Library — Request

**Status (2026-12-16): phase 1 built in `nahoana-tenant-db`** (library table, item and option links, usage, duplicate, migration script; contract 7.32; tests `tests/test_customization_library.py`). Phase 2 (category-level groups with per-item exclusions) is built too (contract 7.34; `tests/test_item_multi_category.py`): see "Phase 2" below. The sections below are the original request (written for sw-db-lambda); where the build differs, "Decisions" says so.

## Request

Allow a `CustomizationGroup` to be defined once and associated with multiple
`Item`s and multiple `ItemOption`s, instead of being copy-pasted into every
item that uses it.

## Gap found

- `CustomizationGroup` and `CustomizationChoice`
  (`src/models/catalog/item.py:8-104`) already declare `table_name` /
  `key_schema` as if they were standalone DynamoDB entities, but neither has
  a DAO and neither is ever persisted on its own — they only exist embedded
  inside `Item.customization_groups[]`.
- Every customization-group/choice endpoint
  (`src/handlers/crud/item_management.py:975-1260`) is nested under
  `/<item_id>/customization-groups[...]`, loads the **whole item**, mutates
  the embedded list, and does a full `ItemDAO.save(item)`. There is no
  item-independent identity for a group — two different items can produce
  colliding `customization_group_id`s with zero deduplication, and editing
  one item's copy of "Flavor Selection" has no effect on any other item's
  copy.
- `OrderLogic.resolve_customization_price`, `snapshot_customizations`, and
  `validate_customizations` (`src/business_logic/sales/order_logic.py:837-951`)
  all resolve groups/choices purely from `item_dict.get("customization_groups")`
  — i.e. from the embedded list on the one item being ordered.
- `ItemOption.capacity` (`item.py:181,192`) has **no explicit link to a
  specific group** — validation just takes "whichever group the client
  submitted selections for" and checks the sum against the selected
  option's `capacity`. This means two options on the same item can't today
  offer different sets of customization groups.

## Requested change

### New standalone table: `CustomizationGroups`

Promote `CustomizationGroup` to an actually-persisted table (it already has
the `table_name`/`key_schema` declared, just unused):
- `src/dao/catalog/customization_group_dao.py` — new `CustomizationGroupDAO(BaseDAO)`.
- `CustomizationChoice` stays **embedded inside the group record** — no
  separate table. Only the group itself needs cross-item identity; choices
  are owned 1:1 by their group, same as today, and the request is to share
  groups, not individual choices.

### Association model (replaces full embedding)

- `Item.customization_group_ids: []` — groups that apply regardless of which
  option is selected (preserves today's effective behavior as the default).
- `ItemOption.customization_group_ids: []` — groups that apply **only** when
  that specific option is selected. This also closes the `capacity`/group
  ambiguity noted above: with an explicit per-option association, different
  options on the same item can finally offer different customization groups.
- Effective groups for an order line = de-duplicated union of
  `item.customization_group_ids` + `selected_option.customization_group_ids`.

### New endpoints

- Library CRUD, item-independent:
  - `POST /api/customization-groups`
  - `GET /api/customization-groups` (list)
  - `PUT /api/customization-groups/<id>`
  - `DELETE /api/customization-groups/<id>` (soft — `status="inactive"`,
    same convention as today)
  - Existing choice sub-endpoints (create/update/delete, bulk-update) move
    to being keyed by `group_id` directly instead of nested under `item_id`.
- Association endpoints (add/remove/set, same shape as the Item
  multi-category plan and the existing `related_items` action pattern):
  - `PUT /api/items/<item_id>/customization-groups` — `{group_ids, action}`
  - `PUT /api/items/<item_id>/options/<option_id>/customization-groups` — `{group_ids, action}`
- **Compat shim**: the existing
  `POST /<item_id>/customization-groups` (create-a-group-while-editing-an-item)
  keeps working — internally it creates a standalone `CustomizationGroups`
  row and auto-associates it to that item, so no immediate UI change is
  required in `sw-admin-console`.

### `order_logic.py` changes

`resolve_customization_price`, `snapshot_customizations`, and
`validate_customizations` switch their group/choice lookup from
`item_dict.get("customization_groups")` to
`CustomizationGroupDAO.batch_get(group_ids)`, where `group_ids` is the
item+option union above. **Today's snapshot-at-order-time immutability must
be preserved** — `snapshot_customizations` freezes group/choice names onto
`OrderItem.customizations` at order creation, so a later edit to a shared
group must never retroactively change a historical order. This is the same
guarantee as today, just sourced from the DAO instead of the embedded list.

### Migration

`scripts/migrate_customization_groups_to_standalone.py` — one-time,
idempotent: for each item's embedded `customization_groups[]`, create a
standalone `CustomizationGroups` row (reusing the existing
`customization_group_id`, already globally unique via `generate_object_id()`),
append its id to `Item.customization_group_ids`, clear the embedded list,
save. **Does not deduplicate** identical groups across items (e.g. two items
both embedding a "Flavor Selection" group become two separate standalone
rows) — merging those into one true shared library entry is a content
decision for the business, called out as an optional manual follow-up, not
something this script should do automatically.

### Consumer impact

Checked directly against both consumer repos (local checkouts):

- **`sw-admin-console`**: `src/controller/ItemController.js`,
  `src/controller/OrderController.js`, `src/controller/InvoiceController.js`,
  `src/validators/orderValidators.js`, `src/validators/itemValidators.js`,
  `src/views/core/order/scripts/{invoicemodal_script,view_script,lineitem_builder}.js`,
  `src/routes/itemRouter.js`, `src/config/routes.js`.
- **`sw-shop-front-lambda`**: `src/controller/OrderController.js`,
  `src/views/public/js/wizard.js`, `tests/e2e/customization.spec.js`.

The response shape for `item.customization_groups` in
`GET /api/items/id/<item_id>` stays the same (full embedded-looking objects)
during the transition — the handler resolves `customization_group_ids` to
full group dicts via `CustomizationGroupDAO.batch_get` and serializes them
in the same `customization_groups[]` array shape consumers already parse.
This keeps the read side fully backward-compatible; only the new
library/association endpoints are additive. `IMPLEMENTATION_SPEC_CUSTOMIZATION_GROUP_LIBRARY.md`
should be dropped into both consumer repos' `docs/` once implemented.
`API_CONTRACT.md` gets a revision-history row and is copied to both repos
per the existing Documentation Sync Rule.

## Acceptance criteria

- A `CustomizationGroup` created via the new library endpoint can be
  associated with two different items and with one specific `ItemOption`
  (not shared itemwide on that item).
- Placing an order against each association correctly resolves pricing and
  produces an independent `OrderItem.customizations` snapshot per order —
  editing the shared group afterward does not change either historical
  order.
- `GET /api/items/id/<item_id>` still returns `customization_groups[]` in
  the existing embedded shape with no code changes required on the consumer
  side.
- `scripts/migrate_customization_groups_to_standalone.py` is safe to run
  more than once and backfills every pre-existing item's groups correctly.

## Decisions (owner, 2026-12-16) and what was built

Editing a shared group changes it for every item that uses it (orders already placed keep their snapshot). The owner's rules for managing that:

1. **Scopes.** A group can be private to one item (a group with a single link), offered only with one **option** of an item, shared by several items, or, in phase 2, offered to every item of a **category** with a per-item **exclusion** list (an excluded item can carry its own group instead).
2. **Inactive or deleted items do not cascade.** Links to an inactive or deleted item are kept and ignored when working out what an item offers, so reactivating an item brings its groups back. A group whose items are all inactive is reported `orphaned` (`GET /usage/<id>`); staff then **reparent** it (link it to another item) or **deactivate** it. Nothing is removed or deactivated automatically.
3. **Reuse.** A group used by one item can be linked to a second, similar item at any time (`PUT /api/items/<id>/customization-groups`). **Duplicate** (`POST /duplicate/<id>`) makes a private copy with new ids for an item that needs a variation.
4. **Draft orders** are revalidated against the current group, so a required group added later can fail an open Draft with the usual `422`; placed orders are not touched (phase 2 adds a clearer error).

### Phase 1: what is built, and how it differs from the request above

- Table `CustomizationGroups` (model `CustomizationGroup`, `src/models/catalog/customization_group.py`), DAO, handler `src/handlers/crud/customization_group_management.py`. Choices stay embedded in their group; an update merges choices by `choice_id` (patch the match, add the rest, never drop one: deactivate with `status`).
- Links are **ids on the item and on the option** (`Item.customization_group_ids`, `ItemOption.customization_group_ids`), as the request said, rather than a separate link table: the order path reads a group by id with one batch read, and "who uses a group" is an admin read over the items. They are read-only on the item routes and change only through the two link routes; a whole-`options[]` resubmission keeps them.
- Order logic finds groups through `src/business_logic/catalog/customization_library.py` (`groups_for`): the item's groups and the selected option's groups. Required groups, capacity, price and the snapshot are unchanged; a library group limited to one option is refused on another option.
- The item read keeps the `customization_groups[]` shape and adds `library` and `option_ids`. `Item.customization_groups` is no longer stored (owner, 2026-12-16: no tenant has data to migrate); an inline `customization_groups[]` in an item body is converted to library groups.
- The nested routes under `/api/items/<id>/customization-groups` still work: creating through them makes a library group and links it; editing a library group through them edits the shared record. The choice sub-routes were **not** re-keyed by group id (the library update takes `choices[]` instead).
- There is no migration script: the embedded form and `scripts/migrate_customization_groups_to_standalone.py` were removed, since no tenant had embedded groups.
- Deploy order: `POST /api/platform/setup-db` (creates `CustomizationGroups`) before the code; the Lambda roles' `nh_*` table patterns already cover it.

### Phase 2 (built 2026-12-16)

`Category.customization_group_ids` plus `Item.excluded_customization_group_ids`; effective groups become: category groups minus the item's exclusions, plus the item's, plus the selected option's, each group once. For an item in several categories (see `ITEM_MULTI_CATEGORY_REQUEST.md`) the union of its categories' groups; an exclusion is per item and group. Also: re-validate Draft orders against an edited required group with a clear error.

Sharing a group between several items or categories is gated by the tenant feature `shared_customization_groups` (default off; contract 7.35): off, a group has one owner (one item, or one category) and a second link answers `403 FEATURE_DISABLED`; duplicate makes a private copy.

**As built:** `Category.customization_group_ids` (read-only on the category routes; changed by `PUT /api/categories/<id>/customization-groups`, `action` add/remove/set); `Item.excluded_customization_group_ids` (changed by `PUT /api/items/<id>/excluded-customization-groups`). `customization_library._ids` resolves category groups (of every category of the item) minus the item's exclusions, then the item's own links (never excluded), then the selected option's. An item read marks an inherited group `from_category`; `usage` lists `categories` and flags `via_category`. The Draft error for a required group added later now says why and what to do (it stays a `422` from the same check; no new revalidation job). Inactive or deleted categories are not skipped (a category link behaves like an item link: kept, never cascaded).

