# Delivery, order tracking and the dropped admin handler

Three handlers from the handler pass (2026-12-13). Delivery and tracking are **service endpoints**: no model, no
table, no CRUD, so `BaseHandler` does not fit. They use the other half of the framework: an `NhBlueprint` that
**declares** each route (role, storefront access, operation id, aliases, deprecation through the manifest), a
`Schema` that validates the body, and `src/business_logic/` for the rules. See the "Service endpoints" section of
[HOWTO_CREATE_HANDLER.md](../HOWTO/HOWTO_CREATE_HANDLER.md). Tests: `tests/test_delivery_tracking.py`. Postman:
`postman/nahoana-tenant-db.delivery.collection.json`, `postman/nahoana-tenant-db.tracking.collection.json`.

## Delivery: `POST /api/delivery/estimate`

`src/handlers/flow/delivery_management.py` (35 lines, was 75), maths in `src/business_logic/sales/delivery_logic.py`.
Same URL, MANAGER minimum for staff (as in `route_roles.py` before), storefront key allowed, same answers:
`fee`, `distance_km`, `in_range`, `geocode_source` (`payload` / `nominatim` / `default`). Pricing and the store
location come from the calling tenant's settings. The fee is `base + km x per_km`, rounded up to a quarter.

Behaviour changes to confirm with the storefront (`nahoana-core-front`) and `nahoana-tenant-admin`:

1. A missing address field is `400 VALIDATION_FAILED` with `data.errors[]`; it was `422` with `missing: [...]`.
2. A field the API doesn't know is refused (`address_id` and `geocode_source`, which the storefront's address object
   carries, are accepted and ignored).
3. `latitude` / `longitude` are range-checked (-90..90, -180..180); `0` is now a valid coordinate (the old test
   `if lat and lon` treated it as missing).

## Order tracking: `GET /api/tracking/<order_id>`

`src/handlers/flow/order_tracking.py`, logic in `src/business_logic/sales/tracking_logic.py`. It was a stub
(`GET /api/tracking/api/orders/<id>/tracking` returned `{"order_id": ...}` and nothing else, with no access check).
Now:

- Access like every order-scoped storefront route: the tenant admin key, or the storefront key with the order's
  `X-Order-Token` (the real token, or a derived order-view link of `read` scope or more). No staff session (it stays
  in `NON_STAFF_ROUTES`). Unknown order, or another tenant's: `404`.
- Answer: `order_id`, `order_number`, `status`, `canceled`, `delivery_method`, `delivery_date`, `steps[]`
  (`done` / `current` / `upcoming`, the order's own Delivery or Pickup flow), `updated_at`. Narrow on purpose: no
  items, prices, client or token data.
- The stub URL is a deprecated alias (manifest `routes`, `Deprecation` / `Link` headers).
- Not stored anywhere: no status history exists, so the timeline is derived from the current status. A real history
  (timestamps per step) would need an order-status log; not part of this change.

## Admin: dropped

`src/handlers/admin_management.py` answered `410 Gone` on every route (everything had moved to `/api/users/*` and
`/api/orders/*`) and was already unmounted. The file, its manifest entries and its contract section are removed;
`/api/admin/*` answers `404`.

## Declarations the framework checks

`delivery_management` and `order_tracking` moved from `unmounted` to `blueprints` (`/delivery`, `/tracking`) in
`route_manifest.json`; their routes declare their own role / storefront access (the `POST /api/delivery/estimate` line
left `route_roles.py`). `scripts/route_table.py` and `tests/test_api_contract_routes.py` cover them
(`SERVICE_BLUEPRINTS`).
