# Fix: `GET /api/orders/list`'s `?q=` search doesn't match `order_number`

## Request

OPS13 follow-up from `sw-admin-console`: `order_number` is now displayed
wherever staff-facing order identification appears (orders list column,
order view title, prep sheet, invoice's "Linked Order" card). The `?q=`
fuzzy search on `GET /api/orders/list` matched `order_id` and client full
name (per `API_CONTRACT.md` v3.5) but not `order_number` — searching by a
real `order_number` value returned zero results.

## Gap found

`src/handlers/order_management.py`, the `q` filter branch of
`get_all_orders()` only checked `order.order_id` and the resolved client
name. `order.order_number` was never consulted.

## Change

Added a third condition to the existing filter comprehension: substring,
case-insensitive match against `order.order_number`, same semantics as the
existing `order_id`/client-name checks. No new endpoint, no new query
param.

`GET /api/orders/list/<status>` and `GET /api/orders/list/client/<client_id>`
don't implement `?q=` filtering at all (confirmed while making this change)
— nothing to update there.

## Acceptance criteria

```
curl -H "X-API-KEY: $X_API_KEY_ADMIN" "$API_BASE_URL/api/orders/list?q=<a real order_number value>&limit=5"
```
returns the matching order.

## Not part of this fix

The current `order_number` format (long generated numeric string) is not
changed by this fix — only search support over whatever it already
contains. A move to a short, human-readable sequential number is a
separate, bigger ask (see `docs/archive/ORDER_NUMBER_HUMAN_READABLE_REQUEST.md`).
