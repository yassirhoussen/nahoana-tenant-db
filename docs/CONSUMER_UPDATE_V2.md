# What changed in nahoana-tenant-db, and what nahoana-tenant-admin and the storefront must do

**To:** the team of `nahoana-tenant-admin` (shared admin console) and the team of the storefront (`nahoana-core-front` / `sw-ecom-lambda`, the "front-lambda").
**From:** `nahoana-tenant-db`. **Date:** 2026-12-17. **Contract:** `API_CONTRACT_V2.md`, version `V2-0.0.1`.

## 1. In one minute

- **Nothing you already call has been removed or renamed.** Everything since contract 7.30 is additive. A consumer that does nothing keeps working, with two small exceptions (section 3.4).
- **There is a new contract file: `API_CONTRACT_V2.md`.** It replaces `API_CONTRACT.md`, which is frozen at revision 7.40 and no longer updated. V2 is generated from the code, so it lists every route with who may call it, every request field with its type and limits, every query parameter and a recorded example. **Copy `API_CONTRACT_V2.md` (and nothing else) into your repo, and stop copying `API_CONTRACT.md`.**
- **New features are behind tenant feature flags and are off by default.** Your UI must read the flags and show a feature only when it is on.
- **Things you must implement to be correct** are in section 4 (admin console) and section 5 (storefront). Section 6 is the deploy order. Section 7 is how to check your work.

## 2. Version control of the contract

`API_CONTRACT_V2.md` carries a document version, `V2-MAJOR.MINOR.PATCH`, starting at `V2-0.0.1`:

| Part | Bump when | What you do |
|---|---|---|
| MAJOR | a breaking change to a route, field, status code or rule | read the row, plan the change, do not deploy blind |
| MINOR | additive: a new route, optional field, error code or setting | adopt when you need it |
| PATCH | the text or an example was fixed; the API did not change | nothing |

The version table is at the top of the file. This is independent of the URL version (`/api/v1/...`).

**Rule for you:** pin the V2 version you built against in your repo (a line in your README or a test that reads the header of the copied file), and when you copy a newer file, read the new rows before merging.

## 3. What changed, for everyone

### 3.1 New: calls and fields since contract 7.30

| Area | What is new | Where to read |
|---|---|---|
| Customization group library | `/api/customization-groups` (list, get, create, update, delete, usage, duplicate); items, options and categories point at library groups; an item read keeps the same `customization_groups[]` shape, plus `library` and `option_ids` | contract: Customization groups, Items |
| Item in several categories | `category_ids` on items; `GET /api/items/list/category/<id>` lists every member | Items |
| Partial payment schedule | `payment_schedule` on invoice reads and the pay-link read; with `payment_due_dates` also `due_date`, `overdue`, `days_overdue` | Invoices, Pay link; `docs/PARTIAL_PAYMENT_SCHEDULE_REQUEST.md` |
| Payment intent | `POST /api/pay-link/<invoice_id>/intent`; payments can be recorded and flagged `needs_review`; `GET /api/payments/review`, `POST /api/payments/review/<id>/resolve` | Pay link, Payments; `docs/PAYMENT_INTENT_INTEGRATION_GUIDE.md` |
| Inventory | stock per item option, an append-only ledger, low-stock list, stock-aware orders | Items, Inventory: stock movements; `docs/INVENTORY_MANAGEMENT_INTEGRATION_GUIDE.md` |
| Stock counts | `/api/inventory/counts`: who counted, when, discrepancies signed off with a decision | Inventory: stock counts; `docs/INVENTORY_STOCK_COUNT_REQUEST.md` |
| Stale drafts | `POST /api/orders/release-stale-drafts` | Orders |
| Tenant limits, time zone, tax | `429 RATE_LIMITED` with `Retry-After`; "today" is the tenant's time zone; tax can be a list of named components | overview sections 4, 9; `docs/multi-tenancy/` |
| Tracing | every answer carries `X-Request-Id`; every tenant answer carries `X-Tenant-Config-Version` | overview section 3 |

### 3.1b Branding (contract `V2-0.0.7`, 2026-12-21; asked for by `nahoana-tenant-admin`)

Request: [ADMIN_CONSOLE_BRANDING_CUSTOMIZATION_REQUEST.md](ADMIN_CONSOLE_BRANDING_CUSTOMIZATION_REQUEST.md).

- **Branding is its own record per tenant**, set only by Nahoana operators (`scripts/tenant_branding.py`); a tenant cannot change it and no API key can write it. A later platform route is planned for the tenant management console.
- `GET /api/tenants/current` now answers **`branding`** (the six original fields plus `accent_color`, `surface_color`, `ink_color`, `sidebar_color`, `sidebar_ink_color`, `logo_dark_url`, `favicon_url`, `welcome_image_url`, `font`, `preset`; unset ones omitted), **`public_mode`** and **`branding_customized`** (false until an operator has written a value: show the console's own default theme then).
- `GET /api/tenants/public/<slug>` (before sign-in) answers `public_mode` and the `branding` block only when it is `full`; for `generic` (the default for new tenants) `branding` is `null`: use the console's own default theme and logo. Unknown or suspended slugs are the same `404`.
- Emails still use the six original fields only. Validate every value before using it in CSS and never put a tenant string into a stylesheet unchecked. The `font` values are `system` and `inter` for now; the console names more.
- Operator step for each environment: run `setup-db` once (it creates the `TenantBranding` table).

### 3.2 New tenant feature flags (all in `GET /api/tenants/current` under `features`)

`inventory`, `partial_payment`, `payment_due_dates`, `multi_category`, `shared_customization_groups`, `store_credit` (off by default); `customization` and `sort_order` (on by default); `order_self_service_mode` (`pay_only` by default). A route that needs a flag answers `403` with `error_code: FEATURE_DISABLED` when it is off. **Always branch on `error_code`, never on the message text.** The full table, with what each flag gates, is `docs/TENANT_FEATURE_FLAGS_REFERENCE.md`.

### 3.3 New tenant settings you may want to expose in a settings screen

`settings.inventory`: `block_on_insufficient_stock`, `low_stock_alerts`, `alert_email`, `low_stock_threshold_default`, `draft_hold_days` (1 to 365, default 7), `count_signoff_by_other` (default false). Others already existed (`partial_payment.*`, `limits.*`, `email.*`, `locale.*`, `tax.*`); see `docs/HOWTO/HOWTO_CREATE_TENANT.md`.

### 3.4 Behaviour that tightened (the only two things that could affect a caller that does nothing)

1. **Date query parameters** (`from`, `to`, `delivery_date_from`, `delivery_date_to` on list routes) now answer `400` for a value that is not an ISO date. A date followed by a time (`2026-12-14T10:00`) is still accepted; a date followed by junk (`2026-12-14abc`) used to be accepted on orders and inventory lists and is now `400`. Send plain `YYYY-MM-DD`.
2. **Unknown query parameters and unknown body fields are `400 VALIDATION_FAILED`** on every route with a declared schema (this has been true route by route for a while; V2 now lists every route's accepted fields so you can check yours). A UI that sends extra fields "just in case" must stop.

### 3.5 Known quirk, unchanged

The order's override history field is spelled `ovverride` in answers. Keep reading that spelling.

### 3.6 Internal changes (no API effect, listed so nobody is surprised)

The code was reorganised (`src/core/api`, `src/core/security`, `src/core/model_helpers`, `src/services`, `src/business_logic`); the Lambda package is now built with precompiled bytecode for faster cold starts; shared helpers were merged. No URL, field or status code changed because of them.

## 4. What `nahoana-tenant-admin` (the shared console) must implement

**Required for correctness**

1. **Read the feature flags from `GET /api/tenants/current` and re-read when `X-Tenant-Config-Version` changes** (it is on every response). Hide or disable screens whose flag is off; do not rely on catching `403`.
2. **Branch on `error_code`**, not on `message`. The full list is Appendix A of the contract. The ones the console must handle: `SESSION_EXPIRED`/`SESSION_REVOKED` (go to sign-in), `ROLE_FORBIDDEN` (hide the action), `FEATURE_DISABLED`, `TENANT_READ_ONLY` (show the workspace as read-only), `VALIDATION_FAILED` (map `data.errors[].field` to the form field), `VERSION_CONFLICT` (412: reload the record and ask the user to redo), `RATE_LIMITED` (wait `Retry-After`), `INSUFFICIENT_STOCK`, `ITEM_UNAVAILABLE`.
3. **Send `X-Client-IP` with the end user's address** on the sign-in routes, so the sign-in throttle is per person, not per console server.
4. **Send `If-Match` with the record's `ETag` on edits** (orders, items, categories, clients and the other single-record updates) and handle `412`. Bulk updates take `if_match` per entry.
5. **Log `X-Request-Id`** of every failed call and show it in the error dialog; it is how we find the call.
6. **Copy `API_CONTRACT_V2.md`, drop `API_CONTRACT.md`**, and fix any field your forms send that is not in the route's body table (3.4).

**Required if the tenant has the `inventory` flag on (new screens)**

7. **Item form, per option:** a "Track stock" switch (`track_inventory`). Turning it on must send `initial_quantity` (the opening count) in the same request, else `400`. Show `quantity_on_hand` read-only; never send a different one (`400`). Optional `low_stock_threshold`.
8. **Stock history** on the option: `GET /api/items/<item_id>/options/<option_id>/stock-movements`, and a "record movement" form: `POST` the same URL `{movement_type, delta, reason}` with types `restock`, `lost`, `damaged`, `expired`, `adjustment`, `write_off`, `theft`. `delta` is signed (positive for `restock`, negative for the losses, either for `adjustment`); `reason` is required for all but `restock`. The answer says whether the move crossed the low-stock level (`low_stock_alert_triggered`). **The console must never call a stock route for an order**: orders move stock by themselves.
9. **Low-stock card:** `GET /api/items/low-stock`.
10. **Stock counts screen** (`/api/inventory/counts`): create a count (`counted_at` is when the shelf was counted, which can be earlier than now; never in the future), show each line's `expected`, `counted`, `variance`, and a **sign-off** action per discrepancy with a decision and a required note. Offer only the decisions that fit the sign of the variance (shortage: `write_off`, `lost`, `damaged`, `expired`, `theft`; surplus: `found`, `unrecorded_restock`; either: `count_error`). **Sign-off needs a signed-in staff user**: an admin-key call is `403`. If `settings.inventory.count_signoff_by_other` is on, the person who counted cannot sign off (disable the button for them; the API answers `403`). A count is `open` until every discrepancy has a decision.
11. **"Release abandoned drafts" button:** `POST /api/orders/release-stale-drafts` `{older_than_days?, dry_run?}`; call with `dry_run: true` first and show the list before confirming. Nothing runs it automatically.
12. **Order errors to show:** `422 ITEM_UNAVAILABLE`, and for tenants that block, `409 INSUFFICIENT_STOCK` with `data.short[]` (`item_id`, `option_id`, `option_name`, `requested_more`, `on_hand`).

**Required if the tenant has `partial_payment` on**

13. **Show the instalment schedule** (`payment_schedule`) on the invoice, with due dates and overdue amounts when `payment_due_dates` is on. It is `null` when the order does not allow partial payment.
14. **Payments needing review:** a list from `GET /api/payments/review` and a "resolve" action `POST /api/payments/review/<payment_id>/resolve` `{note}`. A payment flagged `needs_review` is real money that did not match its payment intent; staff decide what to do.

**Availability, independent of the inventory flag**

15. **`is_available` switch on items** (orderable now) and the `?available=` / `?front_visible=` list filters. An unavailable item cannot be ordered even when stock exists.

**Optional, recommended**

16. Customization group library screens and the category-level groups; the "item in several categories" picker (`category_ids`) when `multi_category` is on. Send `sort_order` only to reorder; with the `sort_order` flag off the API rejects reorders.
17. Watch for `Deprecation` and `Sunset` response headers and surface them in your logs; move to `/api/v1/...` URLs.

## 5. What the storefront (`nahoana-core-front` / `sw-ecom-lambda`, the front-lambda) must implement

**Required for correctness**

1. **Use the storefront key only** and only the routes marked "storefront key" in the contract (default-deny: anything else is `403`). Never ship the admin key to a browser.
2. **Keep the order `access_token`.** `POST /api/orders/create` and `POST /api/preorders/create` return it **once**; it is the only way to read or pay that order later (`X-Order-Token`). If you lose it, only a staff-minted order-view link token can replace it. Send it on every order, invoice and payment call.
3. **Branch on `error_code`** (Appendix A), never on text. Storefront cases: `ITEM_UNAVAILABLE` (remove the item from the cart: "just sold out"), `INSUFFICIENT_STOCK` (`data.short[]` says how many are left; offer to reduce), `FEATURE_DISABLED`, `VALIDATION_FAILED`, `RATE_LIMITED` (back off for `Retry-After`).
4. **Money is a string** (`"20.00"`): do not parse it into a float.
5. **Do not send fields the route does not declare** (400), and send dates as `YYYY-MM-DD` / `YYYY-MM-DDTHH:MM` without a time-zone offset; they are the tenant's local time.

**Required if you take payments through the pay link (`partial_payment` or balance reminders)**

6. **Call the intent route before charging**, in this order: `GET /api/pay-link/<invoice_id>` (shows the balance and `payment_schedule`), `POST /api/pay-link/<invoice_id>/intent` `{amount}` (storefront key + `X-Pay-Link-Token`), charge at the gateway for exactly that amount, then `POST /api/pay-link/<invoice_id>/payments` with `{amount, payment_source: "Helcim"|"Square", transaction_number, intent_token}`. Show the refusals: `BELOW_MINIMUM_DEPOSIT` (`data.minimum`), `AMOUNT_NOT_ALLOWED` (`data.allowed`), `OVER_BALANCE`. Full walk-through: `docs/PAYMENT_INTENT_INTEGRATION_GUIDE.md`.
7. **The pay-link token is single use**: a successful payment consumes it, a failed one frees it. Every token problem is the same generic `403`; show "this link is no longer valid, ask for a new one". Never retry a payment `POST` blindly after a timeout: read the invoice first (a gateway `transaction_number` already recorded is `409 duplicate_transaction`).
8. **Send `transaction_number` exactly as the gateway gave it**, and a `transaction_idempotency_key` if you have one.

**Storefront display**

9. **Item reads now carry `is_available` and, per option, `track_inventory`, `quantity_on_hand`, `low_stock_threshold`.** Show a "sold out" badge instead of hiding an unavailable item and disable add-to-cart. For a tracked option you may show "only N left"; do not treat the count as a guarantee (the order call decides).
10. **Customization:** `customization_groups[]` on an item keeps its shape; a group applies to an option when the option's id is in `option_ids`. When the option has `capacity`, the quantities chosen in a group must add up to exactly that number.
11. **Order-view link** (the "view my order" page): the token arrives in the email link; send it as `X-Order-Token`. Scope `read` shows the order; `pay` also allows the tip and online payments; `full` also allows item edits while the order is `Draft`. A new token retires the previous one: handle `403` on an old link by asking for a new email.

## 6. Order of work and deploy

1. `nahoana-tenant-db` is deployed first (done by its team): run `POST /api/platform/setup-db` on test then prod so the new tables (`StockMovements`, `StockCounts`, `CustomizationGroups`, and the earlier ones) exist.
2. Copy `API_CONTRACT_V2.md` into both repos. Read the version table.
3. **Test environment first.** The test Lambda uses `nh_test_` tables and has its own keys: point your test deployment at it, run your flows, then promote.
4. Turn tenant flags on one tenant at a time with `scripts/tenant_settings.py set <tenant> features.<flag> true` (our side); your UI must already handle the flag off.
5. Order inside your own work: error handling and flag reading (admin 1 to 6, storefront 1 to 5) before the new screens (admin 7 to 15, storefront 6 to 11).

## 7. How to check your work

- **Postman collections** in `postman/` (one per resource, an environment file, and the runner `tests/test_postman_collections.py`) are real, tested requests: copy the request bodies for the routes you build. `docs/HOWTO/HOWTO_POSTMAN.md` explains the variables.
- **The recorded examples** under each route in `API_CONTRACT_V2.md` are the exact bodies and answers from that run (credentials removed).
- **Per-feature walk-throughs:** `docs/INVENTORY_MANAGEMENT_INTEGRATION_GUIDE.md` (both consumers), `docs/PAYMENT_INTENT_INTEGRATION_GUIDE.md` (storefront), `docs/TENANT_FEATURE_FLAGS_REFERENCE.md` (flags), `docs/HOWTO/HOWTO_CREATE_TENANT.md` (tenant settings).
- **Questions or a difference between the contract and the API:** send the `X-Request-Id`, the request and the answer. A difference is a bug on one side and we fix it with a version row.
