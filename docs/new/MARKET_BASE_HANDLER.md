# Markets on BaseHandler

`src/handlers/crud/market_management.py` is the third handler on `BaseHandler` (after categories and discounts;
how to write one: [BASE_HANDLER.md](BASE_HANDLER.md)). Business rules (geocoding, available dates, active messages)
moved to `src/business_logic/catalog/market_logic.py`. Tests: `tests/test_market_handler.py`.

## What collapsed into the base verbs (URL unchanged)

| Route | Verb |
|---|---|
| `POST /create` | `create` (201); one object or an array (all-or-nothing, returns a list) |
| `GET /id/<id>` | `get`, an alias of `find` |
| `GET /list` | `list`, an alias of `find`; `?q` (name), `?status`, `?market_type`, `?sort`, `?order`, `?limit`, `?cursor` |
| `PUT /update/<id>` | `update` (partial; now also `POST`) |
| `GET /status/<value>` | new lookup (`Active` / `Inactive`) |

No delete, purge or bulk verbs: markets are switched off with `status = "Inactive"`, as before.

## Kept as endpoints

- `GET /active`: **not** an alias of `/status/Active`. Same markets, different answer: each carries computed
  `available_dates` (cutoff applied) and only today's active `messages`, in one unpaginated array. `/status/Active`
  returns raw records with pagination.
- `GET /available-dates/<id>`: computed dates for one market (`200` with `[]` when inactive).

## Rules the handler adds

- Typed nested objects: `location`, `extra_dates[]`, `messages[]` (new schema fields `Obj`, `ListOf`, `Coordinate`,
  `Date`); ISO `start_date` / `end_date` / `excluded_dates`; `operation_days` 0-6; `market_type` `seasonal|permanent|pop-up`.
- `status` is `Active` or `Inactive`, any letter case accepted, stored canonical.
- `end_date` not before `start_date`; `cutoff_day` (0-6) and `cutoff_hour` (0-23) go together.
- Geocoding runs on create and when an address field changed; failure never blocks the save.

## Behaviour changes for callers (confirm with `sw-admin-console`)

1. Unknown body fields and query parameters are `400` (update used to ignore them silently).
2. `PUT /update` now accepts `messages`.
3. `status` is normalised to `Active` / `Inactive`; other values are refused.
4. Stricter date, cutoff and nested-object validation; array create reports `[i].field` errors.
5. Responses no longer carry `tenant_id`.

Roles: VIEWER reads, MANAGER writes (declared on the handler; entries removed from `route_roles.py`). The storefront key
reaches only `GET /list`.
