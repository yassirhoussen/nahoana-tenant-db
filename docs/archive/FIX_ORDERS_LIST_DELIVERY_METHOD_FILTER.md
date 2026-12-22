# Backend request — `delivery_method` filter on `GET /api/orders/list`

**Audience:** whoever implements this in `sw-db-lambda`.
**Drafted:** 2026-07-17, discovered while verifying OPS5 (Order Calendar) sort/filter
behavior in production. The order list page (`sw-admin-console`'s
`core/order/list.html`) has shipped a "Delivery method" dropdown (All / Delivery /
Pickup) for a while — it sends `?delivery_method=Delivery` or `?delivery_method=Pickup`
today, and the backend silently ignored it. Confirmed directly against the live
API: filtering `?delivery_method=Pickup` still returns orders with
`delivery_method: "Delivery"` untouched.

## The gap

`API_CONTRACT.md` §2 `GET /list` documented `limit`, `cursor`, `from`, `to`,
`source`, `q`, `status` — no `delivery_method` param existed or ever had, per
the v3.5 changelog entry that introduced search/filter params across six list
endpoints. The BFF had been sending a parameter the backend never
recognized; unrecognized params appear to be silently dropped rather than
erroring, so this had presumably been a no-op since before the dropdown was
added, unnoticed until now.

## Requested change

Add `delivery_method` as a filter on `GET /list`, matching the same
pickup/delivery split already used elsewhere in this system (`Order.create`'s
own documented rule: *"Only the exact value `"Delivery"` (case-insensitive
match) triggers delivery pricing. All other values ... are treated as
pickup."*):

| Param value | Match rule |
|---|---|
| `Delivery` | `delivery_method` exactly equals `"Delivery"` (case-insensitive) |
| `Pickup` | `delivery_method` starts with `"Pickup"` (case-insensitive) — matches any pickup location string, e.g. `"Pickup - Boyce Farmers Market — Fredericton"` |

This mirrors the substring/prefix convention `sw-admin-console` already applies
client- and server-side for the same distinction (`OrderController._tagOrdersWithMarket`,
`board.js`'s `tagOrdersWithMarket`: `dmLower.startsWith('pickup')`). No other
values need to be supported — the UI dropdown only ever sends `Delivery`,
`Pickup`, or omits the param entirely for "All methods".

Combinable with existing filters (`q`, `status`, `from`/`to`,
`delivery_date_from`/`delivery_date_to`, `sort`/`order`) and pagination,
same AND semantics as the rest of §2.

## Not requested

- No filtering by a specific market name (e.g. `?delivery_method=Boyce Farmers
  Market`) — out of scope, and orders have no real `market_id` to key off of
  anyway.
- No change to any other `/list` endpoint.

## Acceptance check

Given orders: `A` `delivery_method: "Delivery"`; `B` `delivery_method: "Pickup -
Boyce Farmers Market — Fredericton"`:

- `GET /list?delivery_method=Delivery` → returns `A`, not `B`.
- `GET /list?delivery_method=Pickup` → returns `B`, not `A`.
- `GET /list` (no `delivery_method`) → returns both, unchanged from today.

No BFF change needed — `OrderController.list()` already forwards
`delivery_method` in its allowed-passthrough list (`buildListUrl`); the
existing UI dropdown starts working the moment this ships.

## Resolution

Implemented in `src/handlers/order_management.py`'s `get_all_orders()`: new
`delivery_method` param added to the `needs_filter` check and applied in the
filtered path per the match rules above. Documented in `API_CONTRACT.md` (v5.1)
and synced to `sw-admin-console`/`sw-shop-front-lambda`. See branch
`bugfix/orders-list-delivery-method-filter`, PR #14.
