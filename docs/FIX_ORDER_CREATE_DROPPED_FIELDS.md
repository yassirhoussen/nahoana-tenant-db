# Fix: order-create handlers silently drop `allow_partial_payment` and `source`

**Status:** Fixed (commit `05990dd`). Found while debugging a live
report: a BFF-created order with `allow_partial_payment: true` in the
request body persisted as `false`.

## Root cause

Both order-creation handlers build the `Order` model from a hand-listed
dict of fields rather than passing the request body through, and both
lists omit two fields that exist on the model. Anything not in the dict
silently falls back to the model's constructor default — `False` for
`allow_partial_payment`, `"in-store"` for `source` — regardless of what the
caller actually sent. No error, no warning, just silent data loss.

Confirmed NOT broken (don't touch): the `Order` model itself
(`src/models/order.py`, constructor + `to_dict()` + `from_dict`-style
reconstruction all correctly handle both fields when passed them), and the
dedicated `PATCH /<order_id>/partial-payment` endpoint
(`toggle_partial_payment`, `order_management.py:980-1015`), which mutates
the field directly and has no dict-construction step.

## Fix 1 — `create_order` (`POST /api/orders/create`)

**File:** `src/handlers/order_management.py`, lines 198-209.

Current:
```python
order_data = {
    "client_id": data.get("client_id"),
    "status": data.get("order_status", "Draft"),
    "delivery_address": delivery_address if delivery_address else None,
    "orderItems": built_order_items,
    "delivery_date": data.get("delivery_date"),
    "delivery_note": data.get("delivery_note"),
    "delivery_method": data.get("delivery_method", "pickup"),
    "discount_ids": discount_ids,
    "created_at": datetime.now(),
    "updated_at": datetime.now(),
}
order = Order(**order_data)
```

Add two keys:
```python
order_data = {
    "client_id": data.get("client_id"),
    "status": data.get("order_status", "Draft"),
    "delivery_address": delivery_address if delivery_address else None,
    "orderItems": built_order_items,
    "delivery_date": data.get("delivery_date"),
    "delivery_note": data.get("delivery_note"),
    "delivery_method": data.get("delivery_method", "pickup"),
    "discount_ids": discount_ids,
    "created_at": datetime.now(),
    "updated_at": datetime.now(),
    "allow_partial_payment": data.get("allow_partial_payment", False),
    "source": data.get("source", "in-store"),
}
order = Order(**order_data)
```

`Order.__init__` already runs `allow_partial_payment` through
`normalize_bool` (`src/models/order.py:186`), so passing the raw value
straight from `data.get(...)` is safe — no need to coerce it here too.

## Fix 2 — `preorder_management.create_order` (`POST /api/preorders/create`)

**File:** `src/handlers/preorder_management.py`, lines 140-151.

This is a second, independent order-creation code path — registered live
in `quart_app.py:78` (`url_prefix="/api/preorders"`), not dead code, despite
the BFF's `config/routes.js` comment suggesting "pre-order flow not
implemented" (that comment only means *this BFF* doesn't call it — the
backend route exists and is reachable by anything else that does).

Same shape, same bug, same fix:
```python
order_data = {
    "client_id": client_id,
    "status": ...,
    "delivery_address": ...,
    "orderItems": ...,
    "delivery_date": ...,
    "delivery_note": ...,
    "delivery_method": ...,
    "discount_ids": ...,
    "created_at": ...,
    "updated_at": ...,
}
```
Add the same two keys, reading from whatever the local variable for the
request body is called in this function (confirm the exact variable name
when editing — it may not be called `data` here, check the function
signature and surrounding code before pasting the fix):
```python
"allow_partial_payment": data.get("allow_partial_payment", False),
"source": data.get("source", "in-store"),
```

## Not fixing now — explicitly out of scope

`update_order` (`PUT /api/orders/update/<order_id>`, `order_management.py:292-381`)
has no update path for `source` at all (it's a fetch-and-mutate handler, not
a dict-construction one — every other field it touches uses an explicit
`if "field" in data: order.field = ...` branch, and `source` simply has no
such branch). This is a **gap, not data corruption** — an existing order's
`source` is preserved untouched, never silently overwritten — so it's lower
priority and not part of this fix. Flag it separately if a real need to
edit `source` post-creation ever comes up.

## Verification after applying both fixes

1. Create an order via `POST /api/orders/create` with
   `"allow_partial_payment": true` in the body. Read it back via
   `GET /api/orders/full/<order_id>` and confirm `allow_partial_payment: true`
   persisted (not `false`).
2. Repeat via `POST /api/preorders/create` with the same payload shape,
   confirm the same.
3. Create an order with no `allow_partial_payment` key in the body at all —
   confirm it still defaults to `false` (don't break the no-op case).
4. Optional: create an order with `"source": "ecommerce"` and confirm it
   persists as `"ecommerce"`, not silently overwritten to `"in-store"`.
