# Items

Handler pass, 2026-12-14. Tests: `tests/test_items_handler.py`. Postman: `postman/nahoana-tenant-db.items.collection.json`.

`src/handlers/crud/item_management.py` is `ItemHandler(BaseHandler)`; rules in `src/business_logic/catalog/item_logic.py`.

- Standard verbs: `list`, `get`, `create`, `update`, `delete` (soft), `bulk_create`, `bulk_update`.
- Lookups: `sku` (unique, `SkuIndex`), `category_id` (`CategoryIndex`), `status`. `GET /list/category/<value>` is an
  alias (storefront allowed); the category may be given by id or by name.
- The list takes `?q` (name, sku), `?status`, `?front_visible` and the sort parameters; `sort_order` applies when the
  tenant has the `sort_order` feature. `categories` use `item_management._find_view(...)` for their `items_in` route.
- Endpoints: `list/available`, `associate/available`, `search`, `update/category`, `update/<id>/<status>`,
  `update-associated-item`, options, sizes and images (create, update, deactivate), and eight customization group and
  choice routes, all behind `require_feature("customization")`.

### Behaviour changes to confirm

1. A body field the API does not know is `400 VALIDATION_FAILED`.
2. `item_id` is no longer accepted on create (the id is generated).
3. `is_front_visible` defaults to false when absent.
