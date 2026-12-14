# Shared Customization Group Library — Request

## Request

Allow a `CustomizationGroup` to be defined once and associated with multiple
`Item`s and multiple `ItemOption`s, instead of being copy-pasted into every
item that uses it.

## Gap found

- `CustomizationGroup` and `CustomizationChoice`
  (`src/models/item.py:8-104`) already declare `table_name` /
  `key_schema` as if they were standalone DynamoDB entities, but neither has
  a DAO and neither is ever persisted on its own — they only exist embedded
  inside `Item.customization_groups[]`.
- Every customization-group/choice endpoint
  (`src/handlers/item_management.py:975-1260`) is nested under
  `/<item_id>/customization-groups[...]`, loads the **whole item**, mutates
  the embedded list, and does a full `ItemDAO.save(item)`. There is no
  item-independent identity for a group — two different items can produce
  colliding `customization_group_id`s with zero deduplication, and editing
  one item's copy of "Flavor Selection" has no effect on any other item's
  copy.
- `OrderLogic.resolve_customization_price`, `snapshot_customizations`, and
  `validate_customizations` (`src/business_logic/order_logic.py:837-951`)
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
- `src/dao/customization_group_dao.py` — new `CustomizationGroupDAO(BaseDAO)`.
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
