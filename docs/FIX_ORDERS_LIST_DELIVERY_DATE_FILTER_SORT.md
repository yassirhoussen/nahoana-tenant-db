# Backend request — `delivery_date` range filter + sort on `GET /api/orders/list`

**Audience:** whoever implements this in `sw-db-lambda`.
**Drafted:** 2026-07-17, prompted by building OPS5 (`ORDER-CALENDAR` — see
`TODO.md`), a month-grid calendar of orders by pickup market / Home Delivery.
Two gaps surfaced while speccing it, one blocking, one a smaller quality-of-life ask.

## Gap 1 (blocking) — `from`/`to` filters the wrong date field

Per `API_CONTRACT.md` §2 `GET /list`:

> `from` — `YYYY-MM-DD` — include orders with `created_at ≥` this date
> `to` — `YYYY-MM-DD` — include orders with `created_at ≤` this date

Every existing consumer of this range (`OrderController._fetchBoardOrders`,
used by the Board, the Kitchen Prep Sheet, and now the Order Calendar) passes
`from`/`to` intending to scope orders by **when they're needed**
(`delivery_date`), not when they were placed. This has been a latent,
accepted gap for the Board/Prep Sheet because their default window is a
rolling "last `BOARD_DEFAULT_WINDOW_DAYS` days through today," which happens
to correlate reasonably with near-term delivery dates in practice — most
orders are placed and fulfilled within a few weeks of each other.

The Order Calendar breaks that correlation. Its entire purpose is
**forward month navigation** — a staff member checking August while it's
July. Calling `GET /list?from=2026-08-01&to=2026-08-31` today would return
only orders *created* in August, silently excluding every order placed in
July (or earlier) for August delivery — i.e. most of the orders the calendar
exists to show.

### Requested change

Add a second, independent date-range filter on `delivery_date`, distinct
from the existing `created_at`-based `from`/`to`:

| Param | Description |
|---|---|
| `delivery_date_from` | `YYYY-MM-DD` — include orders with `delivery_date ≥` this date (inclusive) |
| `delivery_date_to` | `YYYY-MM-DD` — include orders with `delivery_date ≤` this date (inclusive) |

Both optional, both combinable with the existing `from`/`to`/`q`/`status`/
`source` filters (AND semantics, same as the other filters in §2). Existing
`from`/`to` behavior (`created_at`) is unchanged — this is additive, not a
rename.

## Gap 2 (smaller) — no sort option

`GET /list` returns orders in whatever order the underlying scan/query
produces (undocumented, presumably insertion or partition order). Two
BFF-side features want deterministic ordering:

- The order list page (`sw-admin-console`'s `core/order/list.html`) wants
  "sort by delivery date" as a real, server-side sort — the list is
  DataTables `serverSide: true` with cursor pagination, so only one page is
  ever loaded client-side; a client-side sort would only reorder the visible
  page, which is misleading for a sort control.
- The Order Calendar wants results in a predictable order for building its
  day-by-day groups, though this one is a nice-to-have — the BFF already
  groups client-side regardless.

### Requested change

```
GET /api/orders/list?sort=delivery_date&order=asc|desc
```

- `sort`: only `delivery_date` requested for now. (See "Not requested" below
  re: sorting by market — that one doesn't have a clean backend answer yet.)
- `order`: `asc` (default) or `desc`.
- Combinable with pagination (`limit`/`cursor`) — cursor semantics should
  remain stable within a fixed `sort`+`order`+filter combination, same
  guarantee the existing cursor already implies for the unsorted case.

## Not requested

- **Sorting or filtering by market.** Orders have no real `market_id` —
  `sw-admin-console` currently infers a pickup order's market by checking
  whether a market's name is a case-insensitive substring of the free-text
  `delivery_method` field (`OrderController._tagOrdersWithMarket`), entirely
  client/BFF-side. Asking the backend to sort by "market" would require
  either parsing that same free text server-side (duplicating a heuristic
  that's already known to have edge cases — name collisions, home-delivery
  orders never matching) or adding a real `market_id` reference to the Order
  model at creation time. The latter would be the "real" fix, but it's a
  materially bigger change (new field, new write-path validation, backfill
  question for existing orders) than this ticket needs — flagging it here as
  a known adjacent gap, not asking for it now. Market grouping stays
  BFF-side, against whatever page the new `delivery_date` filter narrows it
  to.
- No change to `created_at` `from`/`to` semantics — kept exactly as
  documented.
- No change to any other `/list` endpoint (`/list/client/<id>`,
  `/list/<status>`, etc.) — this request is scoped to the plain `GET /list`.
- No new GSI on `delivery_date` — filtering/sorting runs through the
  existing full-table-scan + Python-filter path, same pattern already used
  for `from`/`to`/`status`/`source`/`q`. Tracked as a future idea in
  `TODO.md` ("`DeliveryDateIndex` GSI for `Order.delivery_date`") since a
  real index needs a HASH+RANGE key design, not a drop-in single-attribute
  GSI.

## Acceptance check

Given orders: `A` created 2026-07-05, `delivery_date` 2026-08-03;
`B` created 2026-08-10, `delivery_date` 2026-08-12:

- `GET /list?delivery_date_from=2026-08-01&delivery_date_to=2026-08-31` →
  returns both `A` and `B`.
- `GET /list?from=2026-08-01&to=2026-08-31` (existing, unchanged) → returns
  only `B` (the one actually *created* in August).
- `GET /list?sort=delivery_date&order=asc` → `A` (2026-08-03) ordered before
  `B` (2026-08-12), regardless of creation order.
- `GET /list?delivery_date_from=2026-08-01&delivery_date_to=2026-08-31&sort=delivery_date&order=desc&limit=1` →
  `B` first page, `next_cursor` present, second page (same filter+sort)
  returns `A`.

No BFF change needed for Gap 1 beyond adding `delivery_date_from`/
`delivery_date_to` to the existing `from`/`to`/`q`/`status`/`source`
passthrough in `OrderController.list()` and `_fetchBoardOrders()`. Gap 2's
BFF change is similarly a one-line addition once `sort`/`order` exist.

## Resolution

Implemented in `src/handlers/order_management.py`'s `get_all_orders()`:
`_apply_order_date_source_filters` renamed to `_apply_order_filters` and
extended with `delivery_date_from`/`delivery_date_to` (orders with no
`delivery_date` are excluded from the range filter when either bound is
set); new `_sort_orders()` helper applies `sort=delivery_date`, with
undated orders always sorted last regardless of `order` direction; both
run through the existing full-scan filtered path, applied after all other
filters and before the offset-cursor slice. An unrecognized `sort` value is
a silent no-op, consistent with how `status`/`source` already behave on
unrecognized input. Documented in `API_CONTRACT.md` (v5.0) and synced to
`sw-admin-console`/`sw-shop-front-lambda`. Branch
`feature/orders-delivery-date-filter-sort`, PR #13 (merged to `main`).
