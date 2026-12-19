# Discounts on BaseHandler

`src/handlers/crud/discount_management.py` is the second handler on `BaseHandler` (after categories,
[CATEGORY_BASE_HANDLER.md](CATEGORY_BASE_HANDLER.md); how to write one: [BASE_HANDLER.md](BASE_HANDLER.md)).
411 lines of hand-written routes became about 130 (of which ~50 are docstring). Tests: `tests/test_discount_handler.py`.

## What collapsed into the base verbs (URL unchanged)

| Route | Verb |
|---|---|
| `POST /create` | `create` (201) |
| `GET /id/<id>` | `get`, an alias of `find` |
| `GET /list` | `list`, an alias of `find`; `?q` (code, name), `?status`, `?type`, `?scope`, `?code`, `?name`, `?sort`, `?order`, `?limit`, `?cursor` |
| `PUT /update/<id>` | `update` (partial; now also `POST`) |
| `POST /bulk-create`, `PUT /bulk-update` | `bulk_create`, `bulk_update` (the latter now also `POST`) |
| `DELETE /delete/<id>` | `delete`, now **soft** |

New from the base: `PUT|POST /bulk-upsert` (matches on `code`), `DELETE /bulk-delete` (soft),
`DELETE /purge/<id>` (hard, ADMIN, audited), `GET /code/<value>` and `GET /status/<value>` (lookups).

## Legacy URLs, now aliases or kept

| Old route | Now |
|---|---|
| `POST /activate/<id>` | Alias of `PUT\|POST /update/<id>/status/<status>` with `status = active` |
| `POST /deactivate/<id>` | Alias of the same view with `status = inactive` |
| `GET /search?...` | Alias of `GET /list` (same filters). It used to call `DiscountDAO.search`, which doesn't exist: it never worked. |
| `GET /lookup?code=` | Alias of `GET /code/<value>` with the field fixed to `code` and the value read from `?code=` (a new generic rule in `BaseHandler._find_view`: an alias that fixes the field but not the value takes it from the query string). Storefront key allowed. Through `check_found()`, `/lookup` alone answers **410** for an inactive or expired discount; `/code/<value>` shows any. 404 unknown, 400 no code. |

## Rules the handler adds (`field_rules`, `check()`)

- Required on create: `name`, `description`, `start_datetime`, `end_datetime`, `discount_value` (>= 0), `scope`.
- `start_datetime` / `end_datetime`: ISO 8601 local date-time (`2026-12-01T09:00`, seconds optional). A bare date or a
  time-zone offset (`Z`, `+02:00`) is refused (new `DateTime` field, `src/core/api/schema.py`).
- `type`: `percent` / `price` / `fixed`; a `percent` value is at most 100.
- `scope` `item` needs `item_id`, `category` needs `category_id`, `associated_items` needs a non-empty
  `associated_item_ids` (new `StrList` field, duplicates dropped). Checked on the record **as it will be saved**, so a
  patch can't leave it inconsistent.
- `end_datetime` is after `start_datetime`.
- A `code` is unique inside a tenant (`409`); omitted, one is generated.
- `status`: one of `DiscountStatus`; the status route allows `active`, `inactive`, `suspended`, `canceled` and refuses a
  deleted discount.

## Behaviour changes for callers (confirm with `sw-admin-console`)

1. `DELETE /delete/<id>` no longer removes the row (`status = "deleted"`); use `DELETE /purge/<id>` for that.
2. Activate / deactivate wrote `"ACTIVE"` / `"INACTIVE"`, which `Discount.is_active` (compares with `"active"`) never
   matched: a discount activated that way was never applied. They now write `"active"` / `"inactive"`.
3. Reads (`list`, `id`, `code`, `search`, `lookup` for staff) need MANAGER; `GET /id/<id>` was VIEWER.
4. Unknown body fields and unknown list filters are `400`; a missing `discount_value` is a `400`, not a `500`.
5. Codes are unique per tenant (`409` on a duplicate).
6. Responses no longer carry `tenant_id`; numbers come back consistently (`min_quantity` is an integer).

Roles: the routes declare their own (`read_role = MANAGER`, `write_role` MANAGER, purge ADMIN); their entries were removed
from `route_roles.py`. The storefront key reaches only `GET /lookup`.

Deprecated in `route_manifest.json` `routes` (served, with `Deprecation` / `Link` headers, no sunset date): `/activate/<id>`, `/deactivate/<id>` (POST and PUT) and `/search`. The categories' `GET /list/status/<value>` is marked the same way.
