# Tenant feature flags and their settings: one reference

Every feature switch of a tenant lives in `settings.features` (nothing is read from the environment). This page is the single place that says, for each
flag: the default, what it needs, what it gates, where the code enforces it, what happens when it is off, and which settings section belongs to it.
`tests/test_feature_flags_doc.py` fails when a flag exists in `FeatureSettings` and is missing here, so this page cannot drift unnoticed.

How to set them: `scripts/tenant_settings.py set <tenant> features.<flag> true` (merges, then validates), or `deploy/tenants/*.json` with `scripts/provision_all.py`.
Guide with every field: `docs/HOWTO/HOWTO_CREATE_TENANT.md`.

## At a glance

| Flag | Default | Needs | Gates | Settings it uses |
|---|---|---|---|---|
| `customization` | **on** | | customization groups on items, categories and the library; new selections on order lines | |
| `shared_customization_groups` | off | `customization` | one group used by more than one item or category | |
| `multi_category` | off | | an item in more than one category | |
| `sort_order` | **on** | | `sort_order` on categories and items | |
| `partial_payment` | off | | `allow_partial_payment` on orders, the instalment schedule, payment intents' partial amounts | `partial_payment.*` |
| `payment_due_dates` | off | `partial_payment` | `due_date` / `overdue` on each instalment | `partial_payment.due_days_before` |
| `store_credit` | off | | issuing and redeeming client credit | |
| `inventory` | off | | stock per option, the ledger, stock counts, low-stock alerts, order stock movements | `inventory.*` |
| `order_self_service_mode` | `pay_only` | | highest scope an order-view link may have (`staff_only` / `pay_only` / `full_self_service`) | `links.*` |
| `order_board` | off | | the prep queue: `GET /api/orders/prep-queue` and `PATCH /api/orders/<id>/prep-status` (also drives the console's board screen) | `board.*` |
| `waitlist` | off | | the waitlist for sold-out items: `POST` / `GET /api/items/<id>/waitlist`, `POST /api/items/<id>/restock-notify` | |
| `bulk_order_status` | off | | `PATCH /api/orders/bulk-status` (one status for up to 100 orders) | |
| `market_hours` | off | | weekly opening hours per market: `GET` / `PUT /api/markets/<id>/hours` | |
| `prep_sheet`, `order_calendar` | off | | **console screens only**: this API has no endpoint behind them | `prep_sheet.*` |

Two rules are checked when settings are written (`FeatureSettings.validate`, so `400` / a refused script, never a silent half state):
`shared_customization_groups` needs `customization`; `payment_due_dates` needs `partial_payment`.

## What "off" means (the same everywhere)

- A **write that would use the feature** is refused with `403 FEATURE_DISABLED`, whoever calls (staff, the tenant admin key, the storefront). Sending the *off value* of a field
  (`allow_partial_payment: false`, an empty list) is harmless.
- **Nothing already stored is deleted or hidden.** Turning a flag off after use leaves the data and keeps reads working; it stops new writes. (Stock counts stop moving, a schedule reads as `null`.)
- A flag never overrides another rule: see "Precedence" below.

## One flag at a time

### `customization` (default on)
- **Gates:** every route that writes a customization group or choice (`@require_feature("customization")` in `item_management.py`, `category_management.py`); the library's create / update / delete
  (`_require_customization` in `customization_group_management.py`); new customization selections on an order line (`order_service.build_items`, `_require_feature`). A line that already
  carried selections is an edit and is allowed.
- **Off:** reading groups still works. Existing orders keep their snapshots.

### `shared_customization_groups` (needs `customization`)
- **Gates:** linking a library group to a second owner (item, option or category): `customization_library`, `403 FEATURE_DISABLED`. One owner is always fine.
- **Off after use:** groups already shared stay shared; a new share is refused.

### `multi_category`
- **Gates:** an item with more than one category (`item_logic.ensure_multi_category`, only when the list **changes**, so an item already in several keeps them), on create, update, bulk and `PUT /update/category`.

### `sort_order` (default on)
- **Gates:** the `sort_order` field of categories and items. Off: a single write **ignores** it; a bulk reorder (`bulk-update`) is **refused** (`when_disabled` in the field rules).

### `partial_payment`
- **Gates:** `allow_partial_payment: true` on order create / update (`403`); `PATCH /orders/<id>/partial-payment`; the `payment_schedule` on invoice reads and the pay-link read (`null` when off or when the
  order does not allow it); the amounts a payment intent allows below the full balance (off: only the whole balance).
- **Settings (`partial_payment`):** `min_deposit_percent`, `min_order_value` (enforced on create / switch-on), `prep_gate_percent` (enforced on `Deposit Received` to `In Preparation`), `schedule`,
  `due_days_before`, `intent_rule`. See `docs/PARTIAL_PAYMENT_SCHEDULE_REQUEST.md`, `docs/PAYMENT_INTENT_INTEGRATION_GUIDE.md`.

### `payment_due_dates` (needs `partial_payment`)
- **Gates:** whether each instalment carries `due_date`, `due_basis`, `overdue_from`, `overdue`, `days_overdue` and the schedule `overdue` / `overdue_amount` (`payment_schedule.py`). Reminder emails are not here: a scheduled job, see `docs/FUTURE_RELEASES.md`.

### `store_credit`
- **Gates:** `POST /api/payments/redeem-credit` and the client store-credit routes (`@require_feature("store_credit")` in `payment_management.py`, `client_management.py`).

### `inventory`
- **Gates:** every stock route (`403 FEATURE_DISABLED`), turning `track_inventory` on, stock counts, and the order-side stock sync / block (`inventory_logic.ensure_feature` / `feature_enabled`).
- **Not gated by it:** `Item.is_available` (see Precedence).
- **Settings (`inventory`):** `block_on_insufficient_stock`, `low_stock_alerts`, `alert_email`, `low_stock_threshold_default`, `draft_hold_days` (default 7: how long an untouched Draft may hold stock before `POST /orders/release-stale-drafts` cancels it), `count_signoff_by_other` (default false: the signer of a stock count's discrepancies must not be the counter). See `docs/INVENTORY_MANAGEMENT_REQUEST.md`, `docs/INVENTORY_STOCK_COUNT_REQUEST.md`.
- **Off after use:** counts, ledger and counts' history stay; they stop moving. Re-enabling resumes from the stored counts.

### `order_self_service_mode`
- Not on/off: `staff_only` (links are `read`), `pay_only` (up to `pay`, the default), `full_self_service` (up to `full`). Applied when a link token is minted (`order_service.mint_link`), so lowering it does not revoke a link already sent.

### `order_board`
- Gates the kitchen view: `GET /api/orders/prep-queue` (the day's orders, earliest first, with what to make) and `PATCH /api/orders/<id>/prep-status` (`pending` / `in_prep` / `ready`). Off: both are `403 FEATURE_DISABLED`. The marker is separate from the order's `status`, so a VIEWER (kitchen staff) can use it.
- The console's board screen reads the same flag.

### `bulk_order_status`
- Off: `PATCH /api/orders/bulk-status` is `403 FEATURE_DISABLED`. Each order still follows the normal status rules when on.

### `market_hours`
- Off: both `/api/markets/<id>/hours` routes are `403 FEATURE_DISABLED` (the storefront read too). `Market.weekly_hours` stays stored when the flag is switched off.

### `waitlist`
- A customer joins a sold-out item's waitlist (`POST /api/items/<id>/waitlist`, storefront key or staff); staff read it (`GET`) and send the restock email (`POST /api/items/<id>/restock-notify`, once per person, counted against `limits.emails_per_day`). Off: all three are `403 FEATURE_DISABLED`. Needs no other flag; stock-based "sold out" only applies when `inventory` is on (otherwise only `is_available: false` counts).

### `prep_sheet`, `order_calendar`
- Stored and returned for the admin console; **no route here changes with them**.

## Precedence between the switches

1. **`is_available: false` always wins.** It blocks adding the item to an order (`422 ITEM_UNAVAILABLE`) whether `inventory` is on or off, and stock never overrides it: a restock does not make an unavailable
   item orderable again, and a tracked option with stock left is still refused if its item is unavailable. With `inventory` **off** it is the only availability control there is.
2. **Stock, when `inventory` is on, is a second, separate check** (`block_on_insufficient_stock`): an option out of stock is refused only when the tenant blocks; an available item with a zero count otherwise
   sells (the count goes negative and is recorded).
3. **`is_front_visible`** controls only whether the storefront lists the item; it has no effect on ordering.
4. **A flag is checked per request, per tenant** (`get_current_tenant().settings.features`), never cached across tenants.

## Adding a flag

1. Add it to `FeatureSettings` (`RULES`, `__init__`, `to_dict`) and to `FEATURES` in `src/business_logic/features.py`; add a dependency rule in `FeatureSettings.validate` if it has one.
2. Enforce it where the feature is used (`require_feature` on a route, `ensure_feature` / `feature_enabled` in business logic); never "if flag" in a handler body that also holds other rules.
3. Add a row and a section to this page (the test fails otherwise), the line in `docs/HOWTO/HOWTO_CREATE_TENANT.md`, `deploy/tenants/tenants.json` for the test tenants, and `set_flag_on` in `tests/test_postman_collections.py`.
