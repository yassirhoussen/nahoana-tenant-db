# Orders and preorders

Handler pass, 2026-12-14. Tests: `tests/test_order_handler.py`, `tests/test_preorder_handler.py`. Postman:
`postman/nahoana-tenant-db.orders.collection.json`, `postman/nahoana-tenant-db.preorders.collection.json`.

## Orders

`src/handlers/crud/order_management.py` is `OrderHandler(BaseHandler)`; the rules live in
`src/business_logic/sales/order_service.py` (statuses, building lines, create/update/items/tip/address, cancel, status
changes, link minting, the order payload).

- Standard verbs: `list`, `get`, `delete` (soft, `DELETE /cancel/<id>`: the order becomes `Canceled`).
- Lookups: `order_number` (unique, `OrderNumberIndex`), `client_id` (`ClientIdIndex`, alias `/list/client/<value>`),
  `status` (`StatusIndex`, alias `/list/<value>`).
- The list takes `?q` (order id, order number, client name), `?status`, `?from`, `?to`, `?delivery_date_from`,
  `?delivery_date_to`, `?delivery_method`, `?source`, `?sort`, `?order`; anything else is a 400. A bad date is a 400.
- Storefront (`ecom`) routes: `get`, `create`, `update`, `update/items`, `update/tip`, `full`. Every one that resolves
  an order checks `order_access_allowed(...)`; reads need `read` scope, the rest the scope the contract names.
- Staff endpoints: `status` (VIEWER; PATCH, PUT and POST), `override-status`, `override-items`, `override-address`
  (ADMIN), `link-token` (MANAGER), `items`, `address`, `next_statuses`, `can_update_items`, `can_cancel`,
  `list/items/<item_id>`, `count/<client_id>/<status>`, `overview`, `partial-payment` (needs the `partial_payment`
  feature).
- Only a staff caller may set `order_status` on create; otherwise the order is `Draft`.
- Real catalogue prices are always server-derived; an item or option that does not resolve is `422`.

### Behaviour changes to confirm with the console and storefront

1. A body field the API does not know is `400 VALIDATION_FAILED` (`order_total` and similar client-computed values
   are ignored on preorder only).
2. `override-items` with an empty list is `400` (it used to wipe the order).
3. The cancel response shape follows the standard envelope (the record, not an ad-hoc dict).
4. `PUT /update/<id>` validates through the schema; see the contract section 2.

## Preorders

`src/handlers/flow/preorder_management.py` (`NhBlueprint`, `POST /api/preorders/create`, MANAGER, storefront allowed) over
`src/business_logic/sales/preorder_logic.py`. It creates the client and the order together.

- `client.client_id` is reused only when the storefront's email or phone matches the stored client (admin scope skips
  the check); otherwise a new client is created silently. Only `CLIENT_FIELDS` of the client object are used.
- The order part is parsed with the same schema as `POST /orders/create`; unknown keys such as `order_total` are
  ignored. A missing catalogue item is `422` (the old handler trusted the payload price).
- The answer is the order payload plus `notification` and the one-time `access_token`.
