# API_CONTRACT_V2: nahoana-tenant-db

**Document version: `V2-0.0.13`** (2026-12-23). Source of truth for the HTTP API of `nahoana-tenant-db`, for its two consumers: the shared admin console (`nahoana-tenant-admin`) and the storefront back end (`nahoana-core-front`).

How this document is made: everything under "Resource reference" (every route, who may call it, request bodies field by field, query parameters, the shape of a record, a recorded request and answer) is **generated from the code** by `scripts/build_contract.py`, and `tests/test_api_contract_v2.py` fails when the file is out of date. Only this overview, the per-resource notes (`docs/contract_v2/notes/`) and the appendix are hand-written. If you find a difference between this file and the running API, it is a bug in the code or in this file: report it with the `X-Request-Id` of the call.

## Document control

Version format `V2-MAJOR.MINOR.PATCH`, independent of the URL version (`/api/v1/...`, see section 2):

- **MAJOR**: a breaking change to a route, field, status code or rule that an existing caller relies on.
- **MINOR**: an additive change: a new route, a new optional field, a new error code, a new setting.
- **PATCH**: the same API described better (a fix to this text or to an example). The code did not change behaviour.

While the version is `V2-0.0.x` (the first edition, still being completed before it is issued to the consumers) every change, additive or not, bumps PATCH; the MAJOR and MINOR rules apply from the first issued edition.

Every change to the API or to this file adds one row below, in the same commit.

| Version | Date | Author | Summary |
|---|---|---|---|
| V2-0.0.13 | 2026-12-23 | Romy Lai (yha) | **`POST /api/orders/create` accepts and ignores `order_total`.** The admin console sends the total it computed; the route refused it as an unknown field (`400 VALIDATION_FAILED`), so every console order create failed with no `order_id`. The field is never read: prices and the total are derived server-side. Any other unknown field is still `400`. |
| V2-0.0.12 | 2026-12-22 | Romy Lai (yha) | **`POST /api/users/reset-password` also accepts the account's email in `username`** (same rule as forgot-password, V2-0.0.11): the console carries what was typed on the forgot form into the reset form, so the reset failed with the generic `400` when that was an email. Nothing else changes (same code, same generic errors, same limits). |
| V2-0.0.11 | 2026-12-22 | Romy Lai (yha) | **`POST /api/users/forgot-password` accepts the account's email address in the `username` field.** A username never contains `@`, so a value with `@` is looked up by email (case ignored) within the workspace. Same generic `200` whether or not the account exists, same per-workspace + typed-value limit, same code (30 minutes). Sign-in, reset-password and every other route still take the username. No new field, so existing callers are unaffected. |
| V2-0.0.10 | 2026-12-22 | Romy Lai (yha) | **Staff-sent invoice mail.** New `POST /api/invoices/<id>/send` (the invoice, or a receipt once it is `Paid`, with a fresh "Pay now" order link when it can still be paid) and `POST /api/invoices/<id>/send-balance-reminder` (the next instalment or a chosen amount, the balance after it, a pay link; feature `partial_payment`). MANAGER or above, never the storefront key. Customer mail: counts against `limits.emails_per_day` (`429 RATE_LIMITED`), leaves from the tenant's own verified sender, French and English by `locale.locales`. Same invoice and recipient within a minute: `409 DUPLICATE_SEND`. New error codes `DUPLICATE_SEND`, `NO_BALANCE_DUE`, `PARTIAL_PAYMENT_NOT_ALLOWED`, `INVOICE_NOT_PAYABLE`, `EMAIL_SEND_FAILED` (502); new audit events `invoice_emailed`, `balance_reminder_sent`. A new link retires the earlier one. |
| V2-0.0.9 | 2026-12-22 | Romy Lai (yha) | **`GET /api/tenants/current/settings` shows `email.sender` and `email.sender_verified` to a VIEWER and MANAGER** (the rest of `email` stays ADMIN), so the console can apply the sender rule when it sends invoice mail itself. |
| V2-0.0.8 | 2026-12-21 | Romy Lai (yha) | **Answers to the console team's questions.** New `GET /api/tenants/current/settings` (operating sections, filtered by role). New `GET /api/stats/period-report` (fees by payment source, tax paid, payments by type, delivery orders, outstanding balances with age buckets, committed revenue). New `GET /api/audit/user-events` (ADMIN: account and sign-in events only). Orders carry `market_id` (create, delivery update, reads, list filter). `GET /api/invoices/list?q=` also matches the order number. Deployed to the test function; not to prod. Text fix: the page size maximum is the platform value (default 100), not a per-tenant setting. |
| V2-0.0.7 | 2026-12-21 | Romy Lai (yha) | **Tenant branding is its own record, delivered with the tenant's information.** `GET /api/tenants/current` now answers `branding` (the six existing fields plus ten new console fields: `accent_color`, `surface_color`, `ink_color`, `sidebar_color`, `sidebar_ink_color`, `logo_dark_url`, `favicon_url`, `welcome_image_url`, `font`, `preset`), `public_mode` and `branding_customized`. `GET /api/tenants/public/<slug>` answers `public_mode` and the `branding` block only for a `full` tenant (`null` for `generic`, the default for new tenants). No route writes branding: only operators, with `scripts/tenant_branding.py`. Text fixes: pay-link tokens are minted by a staff session (MANAGER and above) or the tenant admin key, not the admin key alone; the `discount` order line is accepted from any staff session or the tenant admin key. |
| V2-0.0.6 | 2026-12-18 | Romy Lai (yha) | **Every handler is now declared; no plain Quart blueprint is left.** `/api/users`, `/api/tenants`, `/api/audit` and `/api/platform/...` (tenants and audit) now declare their routes and request bodies, so the reference lists each body field with its type and limits and an operation id per route. **Changed:** a bad body on a users, sign-in or platform route is `400 VALIDATION_FAILED` with `data.errors[]` (it was a hand-written message such as "Field(s) not accepted by this route"); an empty body on an optional-body platform route (`suspend`, `offboard`, `enter`, key `revoke`) is still accepted. `/api/users` answers the same URLs, roles and success shapes; `GET /api/users/<field>/<value>` (field `user_id`) is new, the same view as `/id/<user_id>`; the bulk answers carry `errors[]` (and `etags`) always. Routes, roles and the platform and console key rules are unchanged. |
| V2-0.0.5 | 2026-12-18 | Romy Lai (yha) | **Review fixes, text only.** Section 8 now carries the whole feature-flag reference inline (no outside file needed); the two consumers are named (`nahoana-tenant-admin`, `nahoana-core-front`); section 4 explains the `{{variable}}` placeholders in examples; new section 10.6 summarises the four operations features. No behaviour change. Also: the changelog now says `PATCH /api/orders/bulk-status` (V2-0.0.3 and V2-0.0.4 said `PUT`); a list of the routes that accept several verbs and which one to use (section 4); section 4 states that a route the key may not call is `403`, not `404`; the V2-0.0.1 route count is frozen at 297; versioning rule for the `0.0.x` series (document control). |
| V2-0.0.4 | 2026-12-18 | Romy Lai (yha) | **Feature flags for the operations features.** Two new tenant features, both off by default: `bulk_order_status` gates `PATCH /api/orders/bulk-status`; `market_hours` gates both `/api/markets/<id>/hours` routes (the storefront read too). Off: `403 FEATURE_DISABLED`. `order_board` (prep queue) and `waitlist` were already gated. `GET /api/tenants/current` and the settings `features` object list the two new flags. |
| V2-0.0.3 | 2026-12-18 | Romy Lai (yha) | **Four operations features.** `PATCH /api/orders/bulk-status` (one status for up to 100 orders, partial success). Prep queue, feature `order_board`: `GET /api/orders/prep-queue`, `PATCH /api/orders/<id>/prep-status`; orders gain `prep_status`. Market opening hours: `GET` / `PUT /api/markets/<id>/hours`; markets gain `weekly_hours` (read-only on create and update). Waitlist, new feature `waitlist`: `POST` / `GET /api/items/<id>/waitlist`, `POST /api/items/<id>/restock-notify`; new `Waitlist` table (run `POST /api/platform/setup-db`). New audit type `order_prep_status_changed`. No existing field changed. |
| V2-0.0.2 | 2026-12-17 | Romy Lai (yha) | **Four refusals the first end-to-end run found missing.** `POST /api/items/create` and `PUT /api/items/update/<id>`: an unknown `category_id` is `404` (as `category_ids[]` already was). `POST /api/items/<id>/options/<id>/stock-movements`: a manual stock-out that would take the count below zero is `409 INSUFFICIENT_STOCK`. `POST /api/orders/create`: an unknown `client_id` is `404`. Orders (create, address edits, items edit): a delivery address beyond `max_distance_km` is `422` with the new error code `OUTSIDE_DELIVERY_AREA` instead of being priced with no delivery line. No field added or removed. |
| V2-0.0.1 | 2026-12-17 | Romy Lai (yha) | **First V2 edition.** Replaces `API_CONTRACT.md` (frozen at 7.40, kept only as history). Rebuilt from the code: all 297 mounted method and path pairs (at that edition; the Resource reference below is always current) with their callers and roles, every request field with its type and limits, query parameters, record shapes and recorded examples. Fixes the drift found in V1: three paths it named that are not mounted (`GET /api/clients/get/by/email`, `GET /api/invoices/<id>`, `POST /api/setup-db`, now `POST /api/platform/setup-db`); request fields it never described (items: `item_type`, `short_description`, `related_items`, `combo_items`; payments: `transaction_idempotency_key`). Documents the code layout change (no API change). Known quirk kept for compatibility, see "Known quirks". |

Earlier history (V1, revisions 1.0 to 7.40, 2026-06 to 2026-12-16) stays in `API_CONTRACT.md`.

## 1. What this API is

A multi-tenant JSON API over DynamoDB for retail and food businesses: clients, items and categories, orders, invoices, payments, pay links, discounts, markets, delivery, inventory and stock counts, analytics, staff users and an audit log. One deployment serves many tenants; **a request is always for exactly one tenant, decided by the credential, never by a field the caller sends**. A `tenant_id` in a body is ignored. Every record the API returns belongs to the calling tenant.

Quick start (replace the host and keys):

```bash
# a tenant's back end (admin key) creating a client
curl -s -X POST https://<host>/api/clients/create \
  -H "X-API-KEY: $TENANT_ADMIN_KEY" -H "Content-Type: application/json" \
  -d '{"first_name":"Pat","last_name":"Lee","email":"pat@example.com","phone_number":"5065550101","billing_address":{"civic_number":"1","street_name":"Main St","town":"Moncton","province":"NB","postal_code":"E1C 0A1"}}'

# a staff user in the shared console: sign in, then call with the bearer token
curl -s -X POST https://<host>/api/users/login -H "X-API-KEY: $CONSOLE_KEY" -H "Content-Type: application/json" \
  -d '{"tenant_slug":"acme","username":"pat","password":"..."}'
curl -s https://<host>/api/orders/list?limit=20 -H "X-API-KEY: $CONSOLE_KEY" -H "Authorization: Bearer $ACCESS_TOKEN"
```

## 2. Base URL, versions and deprecation

- Every route is served at `/api/<path>` and at `/api/v1/<path>` (the same route). New code should use `/api/v1/...`; the unversioned form is the legacy alias and serves `v1`.
- `GET /api/versions` (any valid key) lists the versions, their status (`current`, `deprecated`, `sunset`), the per-route deprecations, which reads may be served from the tenant cache and which `DELETE` routes are soft or hard.
- A deprecated version or route still works and answers `Deprecation` (`@<unix time>` or `true`), `Sunset` (HTTP date) and `Link: <replacement>; rel="successor-version"` headers. A retired version answers `410` with `error_code` `API_VERSION_SUNSET`; a retired route `410` `API_ROUTE_RETIRED` (`data.replaced_by` names the replacement).
- Content type is `application/json` for every request with a body.

## 3. Who is calling: credentials

Every request (except `GET /` and `GET /api/health`) must carry `X-API-KEY`. The key kind decides what the call may do.

| Caller | Credential | May call | Tenant comes from |
|---|---|---|---|
| **Tenant admin key** (a tenant's own back end) | `X-API-KEY: <admin key>` | every tenant route, except the console-only routes (login flow, logout, token refresh, update-password) and any `/api/platform` route | the key |
| **Storefront key** (`ecom`) | `X-API-KEY: <ecom key>` | only the routes marked "storefront key" in the reference, and only those the tenant has not denied (`settings.api_access`); order, invoice and payment routes also need an order credential (below) | the key |
| **Console key** + staff session | `X-API-KEY: <console key>` and `Authorization: Bearer <access token>` | the public sign-in routes with the key alone; every other route with a valid session whose role reaches the route's minimum role | the session (the user's workspace) |
| **Platform key** + operator session | `X-API-KEY: <platform key>` and `Authorization: Bearer <operator token>` | only `/api/platform/...` | none (names the tenant it acts on in the path) |

A wrong, revoked or missing key is `401`. A valid key on a route it may not call is `403` (with `error_code` `ROLE_FORBIDDEN` for a staff session below the minimum role). A suspended or offboarding tenant is read-only: writes answer `403 TENANT_READ_ONLY`; a suspended tenant's keys answer `401`.

**Staff roles**, lowest to highest: `VIEWER` < `MANAGER` < `ADMIN` < `SUPER_ADMIN`. A route lists its minimum role; a higher role always satisfies a lower requirement. Some finer rules depend on the data and are in the resource notes (for example a `VIEWER` may only advance an order to its next status; below `ADMIN` a user reaches only their own account). A tenant admin key is not a staff role: it is unrestricted inside the tenant.

**Order credentials (storefront).** An order, invoice or payment route the storefront key may call also needs `X-Order-Token`, because an ID alone is guessable. Either:
- the **order token**: `access_token`, returned **once** by `POST /api/orders/create` and `POST /api/preorders/create`, never recoverable later; or
- an **order-view link token** (`<exp>.<scope>.<hmac>`) minted by staff with `GET /api/orders/<order_id>/link-token?exp=<unix>&scope=read|pay|full`. Scope `read` can view the order, invoice and payments; `pay` can also create payments (online sources only) and set the tip; `full` can also edit items while the order is `Draft`. One live token per order: minting a new one retires the previous, and cancelling the order retires it.

**Pay link** (`X-Pay-Link-Token`). The customer's "pay my balance" page uses `/api/pay-link/<invoice_id>...` with the storefront key plus a single-use token minted by staff (`GET /api/pay-link/<invoice_id>/token?exp=<unix>`). See the Pay link notes.

**Other headers**

| Header | Direction | Meaning |
|---|---|---|
| `X-API-KEY` | request | the key (all callers) |
| `Authorization: Bearer <token>` | request | staff or operator session token |
| `X-Order-Token` | request | order credential (storefront order routes) |
| `X-Pay-Link-Token` | request | pay-link credential |
| `X-Platform-Operator` | request | the typed operator name, only for `POST /api/platform/setup-db` |
| `X-Client-IP` | request | the end user's IP when a back end forwards the request, used to throttle sign-in; absent: the connection address |
| `If-Match` | request | the `ETag` of the record the change is based on (section 7) |
| `X-Request-Id` | request and response | every answer carries one (16 characters). Send your own (8 to 64 of `A-Z a-z 0-9 . _ -`) to trace a call end to end. Quote it when reporting a problem |
| `X-Tenant-Config-Version` | response | the tenant's current settings version; when it changes, re-read `GET /api/tenants/current` |
| `ETag` | response | the record's version, on single-record answers |
| `Retry-After` | response | seconds to wait, on `429` |

## 4. Requests and answers

**Envelope.** Every answer, success or error, is JSON with `message` and `data`:

```json
{ "message": "Category created successfully", "data": { "...": "the record, a list, or a result object" } }
```

A list also carries `pagination`. An error has `data: null` (or a detail object, see section 5) and, for a machine-readable cause, a top-level `error_code`.

**Status codes used**

| Code | Meaning |
|---|---|
| `200` | success; `201` created |
| `400` | the request does not fit the route: unknown or invalid field (`error_code` `VALIDATION_FAILED`, `data.errors[]`), missing body, a rule such as a bad date or an unreachable status change |
| `401` | missing, wrong or revoked key; missing or expired session (`SESSION_REQUIRED`, `SESSION_EXPIRED`, `SESSION_REVOKED`) |
| `403` | not allowed: key kind, role (`ROLE_FORBIDDEN`), feature off (`FEATURE_DISABLED`), read-only tenant (`TENANT_READ_ONLY`), wrong or missing order token |
| `404` | no such record, or no such route. A route that exists but that the key may not call is `403`, never `404` |
| `409` | a conflict with current state: duplicate, already done, not payable, stock (`INSUFFICIENT_STOCK`) |
| `410` | retired API version or route |
| `412` / `428` | `If-Match` no longer matches (`VERSION_CONFLICT`) / the route insists on `If-Match` (`IF_MATCH_REQUIRED`) |
| `422` | well-formed but refused by a business rule (for example `ITEM_UNAVAILABLE`, a discount that is not active) |
| `429` | rate limited (`RATE_LIMITED`, `Retry-After`) |
| `5xx` | a bug or an outage; always carries `X-Request-Id`. Never retry a `POST` that moves money blindly: look the payment up first |

**Validation errors** list every problem at once:

```json
{
  "message": "The request does not fit this resource",
  "data": { "errors": [ { "field": "discount_value", "code": "INVALID_VALUE", "message": "must be at least 0" } ] },
  "error_code": "VALIDATION_FAILED"
}
```

Field error `code` is one of `REQUIRED`, `INVALID_TYPE`, `INVALID_VALUE`, `TOO_LONG`, `TOO_SHORT`, `UNKNOWN_FIELD`, `FEATURE_DISABLED`. Unknown fields are rejected (not silently ignored) on every route that declares a body schema, except where a field says "ignored when off". A field tied to a tenant feature is dropped silently or refused with `403 FEATURE_DISABLED`, as the reference says per field.

**Data formats**

| Kind | Format |
|---|---|
| Money and other decimals | sent as a number or a decimal string; **always returned as a string** (`"20.00"`), never a float. Do arithmetic with a decimal type |
| Dates | `YYYY-MM-DD` |
| Date-times | `YYYY-MM-DDTHH:MM[:SS]` **without** a time-zone offset (an offset is refused). They are the tenant's local wall clock (`settings.locale.timezone`). Records returned carry `created_at` / `updated_at` as ISO strings |
| Booleans | JSON `true` / `false`. Where the reference says "boolean" a string `"false"` is refused |
| IDs | opaque strings with a type prefix (`orders_3a04ea518c9e`); never parse them. Human-readable numbers (`order_number`, `invoice_number`, for example `NH-261216-08214`) are for display and search, not keys |
| Enums | exact strings as listed (case matters unless the reference says case-insensitive) |

**Placeholders in examples.** Paths in the recorded examples such as `GET /api/users/{{user_id}}` use `{{name}}` as a variable (the Postman collections fill it with the ID the earlier step created). It is never literal text: send the real ID.

**Routes that accept several verbs.** A few routes answer to more than one method and the Resource reference lists each as its own entry with the same text. They are one route; use the canonical method:

| Route | Use | Also accepted |
|---|---|---|
| `/api/orders/bulk-status` | `PATCH` | `PUT`, `POST` |
| `/api/orders/<order_id>/prep-status` | `PATCH` | `PUT`, `POST` |
| `/api/markets/<market_id>/hours` | `PUT` (read: `GET`) | `POST` |

## 5. Listing, searching, sorting, paging

Every list route (`/list`, `/<field>/<value>`) takes the same parameters, and says which fields `q`, filters and `sort` apply to:

- `?limit=N` (default and maximum set by the platform, normally 20 and 100) and `?cursor=<opaque>`. The answer carries
  `"pagination": {"limit": 20, "cursor": null, "next_cursor": "eyJ...", "has_more": true}`. Pass `next_cursor` back verbatim as `cursor`; `next_cursor: null` is the last page. Cursors are offsets into a stable result set; do not build them.
- `?q=` case-insensitive contains-search over the fields the route names.
- `?<field>=value` exact filters on the fields the route names.
- `?sort=<field>&order=asc|desc`; records with no value for the field come last.
- An unknown parameter is `400 VALIDATION_FAILED`, not ignored.
- `GET /<resource>/<field>/<value>` looks one or more records up by a declared field; an alias such as `/id/<value>` or `/name/<value>` is the same view with the field fixed. `?exact=true` makes the match exact instead of "contains".

## 6. Deleting

`DELETE .../delete/<id>` is a **soft** delete (the record stays, with a deleted or inactive status) and `DELETE .../purge/<id>` a **hard** delete, where the route exists; `GET /api/versions` lists which is which. A deleted record is hidden from lists but not from direct lookup unless the resource notes say otherwise.

## 7. Concurrent edits (ETag / If-Match)

A single-record answer carries `ETag: "<updated_at>"`. Send it back as `If-Match` on the update so the change is saved only if nobody else changed the record: otherwise `412 VERSION_CONFLICT` with `data.current_etag`; read the record again and retry. Without `If-Match` the last write wins, except on routes that say they require it (`428 IF_MATCH_REQUIRED`). In a bulk update each entry may carry its own `if_match`.

## 8. Tenant settings and feature flags

Each tenant has settings (`GET /api/tenants/current` returns the subset a client may read: features, branding, locale, store) and feature flags in `settings.features`. Nothing is read from the environment.

**What "off" means (the same for every flag).**
- A write that would use the feature is refused with `403 FEATURE_DISABLED`, whoever calls (staff, the tenant admin key, the storefront). Sending the *off value* of a field (`allow_partial_payment: false`, an empty list) is harmless. Two exceptions: with `sort_order` off a single write ignores the field and only a bulk reorder is refused; with `customization` on or off, a line that already carried selections is an edit and is allowed.
- Nothing already stored is deleted or hidden. Turning a flag off after use keeps the data and keeps reads working; it only stops new writes.
- Two rules are checked when settings are written (`400`): `shared_customization_groups` needs `customization`; `payment_due_dates` needs `partial_payment`.
- A flag is checked per request and per tenant, never cached across tenants. Read `X-Tenant-Config-Version` to know when to re-read the settings.

| Flag | Default | Needs | When on, it allows | Settings section |
|---|---|---|---|---|
| `customization` | **on** | | customization groups on items, categories and the library; new selections on order lines. Off: reading groups still works, existing orders keep their snapshots | |
| `shared_customization_groups` | off | `customization` | one library group used by more than one item, option or category (one owner is always fine). Off after use: groups already shared stay shared | |
| `multi_category` | off | | an item in more than one category (checked only when the list changes) | |
| `sort_order` | **on** | | `sort_order` on categories and items | |
| `partial_payment` | off | | `allow_partial_payment: true` on orders, `PATCH /api/orders/<id>/partial-payment`, `payment_schedule` on invoice and pay-link reads (`null` when off), part-payments in a payment intent (off: only the whole balance) | `partial_payment.*` (`min_deposit_percent`, `min_order_value`, `prep_gate_percent`, `schedule`, `due_days_before`, `intent_rule`) |
| `payment_due_dates` | off | `partial_payment` | `due_date`, `due_basis`, `overdue_from`, `overdue`, `days_overdue` on each instalment and `overdue` / `overdue_amount` on the schedule | `partial_payment.due_days_before` |
| `store_credit` | off | | `POST /api/payments/redeem-credit` and the client store-credit routes | |
| `inventory` | off | | stock per option, the ledger, stock counts, low-stock alerts, order stock movements, `POST /api/orders/release-stale-drafts`. Not gated by it: `Item.is_available`. Off after use: counts and ledger stay, they stop moving; re-enabling resumes from the stored counts | `inventory.*` (`block_on_insufficient_stock`, `low_stock_alerts`, `alert_email`, `low_stock_threshold_default`, `draft_hold_days`, `count_signoff_by_other`) |
| `order_self_service_mode` | `pay_only` | | not on/off: the highest scope an order-view link may have: `staff_only` (`read`), `pay_only` (up to `pay`), `full_self_service` (up to `full`). Applied when a link is minted, so lowering it does not revoke a link already sent | `links.*` |
| `order_board` | off | | the prep queue: `GET /api/orders/prep-queue` and `PATCH /api/orders/<id>/prep-status` (a `VIEWER` may use them). Also drives the console's board screen | `board.*` |
| `waitlist` | off | | `POST` / `GET /api/items/<id>/waitlist` and `POST /api/items/<id>/restock-notify` (counted against `limits.emails_per_day`). Needs no other flag; stock-based "sold out" counts only when `inventory` is on | |
| `bulk_order_status` | off | | `PATCH /api/orders/bulk-status` (`PUT` and `POST` are accepted too). Each order still follows the normal status rules | |
| `market_hours` | off | | `GET` / `PUT /api/markets/<id>/hours` (`POST` is accepted too), the storefront read included. `Market.weekly_hours` stays stored when switched off | |
| `prep_sheet`, `order_calendar` | off | | **console screens only**: this API has no route behind them; the values are stored and returned for the admin console | `prep_sheet.*` |

Defaults in code: `customization` and `sort_order` on, everything else off, `order_self_service_mode` `pay_only`.

**Which availability rule wins.**
1. `is_available: false` always wins: adding the item to an order is `422 ITEM_UNAVAILABLE` whether `inventory` is on or off, and a restock does not make an unavailable item orderable again. With `inventory` off it is the only availability control.
2. With `inventory` on, stock is a second, separate check (`block_on_insufficient_stock`): an option out of stock is refused only when the tenant blocks; otherwise the count goes negative and is recorded.
3. `is_front_visible` only controls whether the storefront lists the item; it has no effect on ordering.

## 9. Limits

Each tenant has a per-minute request limit per key kind (platform defaults 600 for the admin key and staff sessions together, 300 for the storefront key; the tenant's `limits` setting overrides, `0` = none) and per-day caps on customer and internal emails, staff sign-in emails and address lookups. Past the request limit: `429 RATE_LIMITED` with `Retry-After`. Health checks and platform calls are not counted.

## 10. Core flows

### 10.1 Staff sign-in (shared console)

1. `POST /api/users/login` with the console key and `{tenant_slug, username, password}`. The answer is `{access_token, expires_at, mfa_required: false, user, tenant}` for a user with `mfa` off. When the user has a second factor the answer is `{mfa_required: true, challenge_token, mfa_type, expires_at}` instead: finish with `POST /api/users/verify-otp` `{challenge_token, otp}` using the one-time code emailed to the user (`POST /api/users/resend-otp` `{challenge_token}` sends a new one), which returns the session.
2. Send `Authorization: Bearer <access_token>` with the console key on every later call. The token is re-checked in full on each call (session, user, tenant, role), so a role change or revocation takes effect at once.
3. `POST /api/users/token/refresh` extends a session; `POST /api/users/logout` ends it (a dead token still answers success).
4. Forgotten password: `POST /api/users/forgot-password` (always the same generic answer), then `POST /api/users/reset-password` with `{tenant_slug, username, reset_code, new_password}`. `GET /api/users/password-rules` returns the rules to show before the user types.
5. Unknown workspace and wrong credentials answer alike, so the API does not reveal which workspaces or users exist.

### 10.2 Order lifecycle

Statuses and the moves the API allows (`Canceled` is reachable from any status before preparation, and from `Ready for delivery` and `In Transit`):

| From | To |
|---|---|
| `Draft` | `Placed`, `Deposit Received`, `Canceled` |
| `Placed` | `Confirmed`, `Canceled` |
| `Confirmed` | `Deposit Received`, `Payment Received`, `Canceled` |
| `Deposit Received` | `Payment Received`, `In Preparation` (leaving it any other way needs the balance paid), `Canceled` |
| `Payment Received` | `In Preparation`, `Canceled` |
| `In Preparation` | `Ready for pick-up`, `Ready for delivery` |
| `Ready for pick-up` | `Completed` (terminal, pickup flow) |
| `Ready for delivery` | `In Transit`, `Canceled` |
| `In Transit` | `Delivered` (terminal, delivery flow), `Canceled` |

`GET /api/orders/next_statuses/<order_id>` returns the moves open to an order right now; `PATCH /api/orders/status/<order_id>` makes one. Payments move the status by themselves (full payment: `Payment Received`, invoice `Paid`; a partial payment on an order that allows it: `Deposit Received`, invoice `Pending`). Override routes (`override-status`, `override-items`, `override-address`) are for `ADMIN` and are audited. Item and delivery changes are allowed only while the order is `Draft`; `Delivered` and `Completed` block further edits and cancellation.

`GET /api/orders/full/<order_id>` returns `{order, client, items, invoices, payments, summary}`: `items` are the priced lines (unit price, subtotal, discounts, taxes), and `summary` carries `pre_discount_total`, `discount_total`, `discounted_subtotal`, `taxable_subtotal`, `non_taxable_subtotal`, `tax`, `taxes[]`, `total_before_charge`, `charge_amount`, `charge_type`, `total_after_charge`, `tip_amount`, `payment_total`, `balance_due` and `currency`. Plain order reads return the stored order only. Delivery orders are priced by distance (geocoded address) and refused outside the tenant's delivery area; if geocoding fails the tenant's default delivery fee applies. Tip and discount lines (`item_id` `tip` and `discount`) are sentinel lines: the tip has one entry point (`PUT /api/orders/update/<id>/tip`), the discount sentinel is for staff only.

### 10.3 Payments

`POST /api/payments/create` records a payment against an order and invoice. The server computes the outcome (stage, invoice status, order status) and never trusts the client's `payment_stage`. It refuses a dead order or invoice (`409`), and a repeated gateway `transaction_number` (`409`, `error_code` `duplicate_transaction`), atomically. Email notifications to the business and the customer are fire-and-forget: their failure never fails the payment. A storefront call with an order-view token of scope `pay` may only record `Helcim` or `Square` payments (forced `payment_method` `Online`). Refunds: `DELETE /api/payments/refund/<payment_id>` and `POST /api/payments/refund/manual/<payment_id>` (cash, Square, e-transfer, internal; no gateway call). Allowed `payment_source` values: `Helcim`, `Square`, `Cash`, `E-Transfer`, `Internal`.

### 10.4 Pay link and payment intent (customer pays a balance)

1. Staff mint a link token: `GET /api/pay-link/<invoice_id>/token?exp=<unix>` (a staff session with role MANAGER or above, or the tenant admin key; never the storefront key; refuses a dead order or invoice). Only the newest token per invoice is valid.
2. The storefront reads `GET /api/pay-link/<invoice_id>` (storefront key + `X-Pay-Link-Token`) for the amount due.
3. Before charging, `POST /api/pay-link/<invoice_id>/intent` returns a short-lived `intent_token` for the chosen amount (checked against the tenant's minimum-deposit rule: `BELOW_MINIMUM_DEPOSIT`, `AMOUNT_NOT_ALLOWED`, `OVER_BALANCE`).
4. After the gateway charge, `POST /api/pay-link/<invoice_id>/payments` records it with the `transaction_number` and the `intent_token`. The link token is consumed by a successful payment (single use); a failed payment frees it for a retry. A payment whose amount does not match its intent is recorded and flagged `needs_review` for staff, not refused after the money moved.

### 10.5 Inventory and stock counts (feature `inventory`)

Stock is tracked per item **option** (`track_inventory`, `quantity_on_hand` read-only, `low_stock_threshold`). The count only moves through the append-only ledger (`/api/inventory/stock-movements`): orders write `sale` and `return` rows by themselves, staff write `restock`, `lost`, `damaged`, `expired`, `adjustment`, `write_off`, `theft` (reason required except for `restock`). With `settings.inventory.block_on_insufficient_stock` an order asking for more than is on hand is `409 INSUFFICIENT_STOCK` (`data.short[]`), decided atomically so two simultaneous orders cannot both take the last unit; an order line for an item with `is_available: false` is `422 ITEM_UNAVAILABLE` whether or not the feature is on. Turning tracking on needs `initial_quantity` (the opening count). `POST /api/orders/release-stale-drafts` cancels Draft orders untouched for `inventory.draft_hold_days` that hold stock. Stock counts (`/api/inventory/counts`) record who counted, when, and per option expected versus counted; each difference is signed off by a signed-in staff user with a decision (`write_off`, `lost`, `damaged`, `expired`, `theft` for a shortage; `found`, `unrecorded_restock` for a surplus; `count_error` for either), which writes the movement. With `inventory.count_signoff_by_other` the signer must differ from the counter.

### 10.6 Operations features (each behind its own flag)

All four are `403 FEATURE_DISABLED` while their flag is off (section 8). Request fields and answers are in the Orders, Markets and Items references.

- **Bulk order status** (`bulk_order_status`): `PATCH /api/orders/bulk-status` applies one status to up to 100 orders (`MANAGER`+). Partial success: the answer has `updated[]` and `errors[]` and is `200` whenever the request itself is valid, so inspect `errors[]`. Every order follows the normal status rules from 10.2.
- **Prep queue** (`order_board`): `GET /api/orders/prep-queue?date=YYYY-MM-DD` lists the orders due that day (default today in the tenant's time zone) that are between `Confirmed` and ready, earliest first, with the lines to make and a `counts` tally. `PATCH /api/orders/<id>/prep-status` sets `pending`, `in_prep` or `ready` (`VIEWER`+). It never changes the order's `status`, is audited (`order_prep_status_changed`), and every order record now carries `prep_status`.
- **Market opening hours** (`market_hours`): `GET /api/markets/<id>/hours` returns the weekly hours and whether the market is open now (storefront key allowed); `PUT` replaces them (`MANAGER`+, audited; `[]` clears). `weekly_hours` on a market is read-only on create and update.
- **Waitlist** (`waitlist`): a customer joins a sold-out item's waitlist with `POST /api/items/<id>/waitlist` (storefront key or `MANAGER`+; `201` first time, `200` when the same email asks again, `409` while in stock). Staff list it with `GET` (`VIEWER`+) and email everyone now in stock with `POST /api/items/<id>/restock-notify` (`MANAGER`+, once per person, `dry_run` available). A new `Waitlist` table must exist: run `POST /api/platform/setup-db`. There is no reservation: the first to order gets the stock.

## 11. Known quirks (kept for compatibility)

- The order record's override history field is spelled **`ovverride`** (sic) in answers. It is part of the stored shape; do not rely on a corrected spelling until a MAJOR change says so.
- Several record fields in answers are declared as free JSON (`any JSON` in the reference tables) because the record carries nested structures; the recorded example under each route shows the real shape.
- `GET /api/stats/...` report routes validate their date filters but have no typed record; see the Analytics notes.

---

# Resource reference

Generated from the code by `scripts/build_contract.py`. Resources, in order: [Staff users, login and sessions](#staff-users-login-and-sessions), [Tenant information (console login page)](#tenant-information-console-login-page), [Clients](#clients), [Items](#items), [Categories](#categories), [Customization groups (library)](#customization-groups-library), [Discounts](#discounts), [Markets](#markets), [Orders](#orders), [Preorders (storefront)](#preorders-storefront), [Invoices](#invoices), [Payments](#payments), [Pay link (customer payment)](#pay-link-customer-payment), [Inventory: stock movements](#inventory-stock-movements), [Inventory: stock counts](#inventory-stock-counts), [Delivery](#delivery), [Order tracking](#order-tracking), [Notifications and inquiries](#notifications-and-inquiries), [Analytics and reports](#analytics-and-reports), [Audit log](#audit-log), [Platform: tenants (operators)](#platform-tenants-operators), [Service routes](#service-routes).

## Staff users, login and sessions

**Request bodies.** Every `/api/users` route declares its body, so the field tables in the reference list each field with its type and limits. A missing required field, a wrong type, a value outside an enum or an unknown field is `400 VALIDATION_FAILED` with `data.errors[]` (section 4). Business rules (rank, last admin, taken email or username, password strength) are answered with their own `error_code`. What each route reads:

| Route | Body |
|---|---|
| `POST /api/users/login` | `tenant_slug`, `username`, `password` (all required) |
| `POST /api/users/verify-otp` | `challenge_token`, `otp` |
| `POST /api/users/resend-otp` | `challenge_token` |
| `POST /api/users/forgot-password` | `tenant_slug`, `username` (may also hold the account's **email address**: a value with `@` is looked up by email, since a username never contains one). Always answers the same generic message, whether or not the account exists. The code is emailed (valid 30 minutes, 5 wrong tries kill it) |
| `POST /api/users/reset-password` | `tenant_slug`, `username` (or the account's email, as in forgot-password), `reset_code`, `new_password` (and optionally `confirm_password`) |
| `POST /api/users/update-password` | `current_password`, `new_password`. The new one may not equal the current one (`PASSWORD_TOO_WEAK`, reason `same_as_current`) |
| `POST /api/users/create` | `username` (3 to 64 characters: letters, digits, `.` `_` `-`), `email`, `firstname` or `first_name`, `lastname` or `last_name`, `phone`, `role` (default `VIEWER`), `status`, `mfa`, `client_id`. No password: a set-password link is emailed. An email that belongs to a deleted account reactivates it (`200` instead of `201`). `EMAIL_TAKEN` / `USERNAME_TAKEN` are `409` |
| `PUT /api/users/update/<user_id>` | profile only: `firstname`/`first_name`, `lastname`/`last_name`, `email`, `phone` |
| `PUT /api/users/<user_id>/status`, `/mfa`, `/role` | exactly `status`, `mfa` or `role` |
| `POST /api/users/bulk-create`, `PUT /api/users/bulk-update` | one object or a list; partial success: the answer has `created[]` / `updated[]` and `errors[]`, and the status is `200`/`201` as long as the request itself parsed. Inspect `errors[]` |

`mfa` is one of `none`, `email`, `sms`, `push`, `otp`; in practice `none` and `email` are what the sign-in flow completes. Roles and what each may do: see section 3 of the overview. Below `ADMIN` a user reaches only their own account; an `ADMIN` cannot act on a user of higher rank. The last active `ADMIN` of a tenant cannot be demoted, disabled or deleted (`LAST_ADMIN`). Revoking sessions, changing the role, disabling or deleting a user ends their live sessions at once.

**Sign-in throttling.** Failed sign-ins lock the account for a period (`locked`, `locked_until` on the user); `POST /api/users/<user_id>/unlock` (ADMIN) clears it. Forward the end user's address in `X-Client-IP` so the throttle is per person, not per console server.

**Account audit for an ADMIN.** `GET /api/audit/user-events?from=&to=` (a signed-in ADMIN or SUPER_ADMIN session, never a key; same window rules, filters and pagination as `GET /api/audit/events`) lists only account and sign-in events of the session's tenant: `login_success`, `login_failure`, `account_locked`, `account_unlocked`, `logout`, `session_revoked`, `password_reset`, `password_changed`, `user_created`, `user_updated`, `user_role_changed`, `user_status_changed`, `user_mfa_changed`, `user_sessions_revoked`, `user_deleted`. An `event_type` outside that set is `400`. Reading is itself audited (`audit_read`). The full log and the CSV export stay SUPER_ADMIN only.

Mounted at `/api/users` (`/api/v1/users` is the same route).

### GET `/api/users/<field>/<value>`

The one read route. `field` and `value` come from the URL, or are fixed by an alias; `/list` is the
alias with neither: every record, through the same filters, order and paging.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Same view also at:** `/api/users/id/<value>`, `/api/users/list`
- **Operation id:** `users.find`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `username`, `email`, `firstname`, `lastname` |
| `status` | exact-match filter on `status` |
| `role` | exact-match filter on the user's role |
| `exact` | `true`: an exact match on the looked-up value instead of a contains match (`1`, `true`, `yes`) |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `user_id` | string |
| `tenant_id` | string |
| `username` | string |
| `email` | string |
| `phone` | string |
| `firstname` | string |
| `lastname` | string |
| `client_id` | string |
| `role` | string |
| `status` | string |
| `mfa` | string |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `otp_expiry` | any JSON |
| `last_login_at` | any JSON |
| `last_failed_login_at` | any JSON |
| `failed_login_count` | any JSON |
| `locked_until` | any JSON |
| `locked` | any JSON |

**Example** (`200`): `GET /api/users/id/{{user_id}}`

Answer:

```json
{
  "data": {
    "client_id": "",
    "created_at": "2026-12-16T02:02:26.160642",
    "email": "pm1797400946062@postman.example.test",
    "failed_login_count": 0,
    "firstname": "",
    "last_failed_login_at": null,
    "last_login_at": null,
    "lastname": "",
    "locked": false,
    "locked_until": null,
    "mfa": "none",
    "otp_expiry": null,
    "phone": "",
    "role": "VIEWER",
    "status": "active",
    "tenant_id": "a",
    "updated_at": "2026-12-16T02:02:26.160649",
    "user_id": "users_87e21f149b91",
    "username": "pm1797400946062"
  },
  "message": "User found"
}
```

**Example error** (`404`): `GET /api/users/id/users_missing`

Answer:

```json
{
  "data": null,
  "message": "User not found"
}
```

### DELETE `/api/users/<user_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `users.delete`

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `user_id` | string |
| `tenant_id` | string |
| `username` | string |
| `email` | string |
| `phone` | string |
| `firstname` | string |
| `lastname` | string |
| `client_id` | string |
| `role` | string |
| `status` | string |
| `mfa` | string |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `otp_expiry` | any JSON |
| `last_login_at` | any JSON |
| `last_failed_login_at` | any JSON |
| `failed_login_count` | any JSON |
| `locked_until` | any JSON |
| `locked` | any JSON |

**Example** (`200`): `DELETE /api/users/{{user_id}}`

Answer:

```json
{
  "data": {
    "user_id": "users_87e21f149b91"
  },
  "message": "User deleted successfully"
}
```

**Example error** (`404`): `DELETE /api/users/users_missing`

Answer:

```json
{
  "data": null,
  "message": "User not found"
}
```

### PUT `/api/users/<user_id>/grant-admin`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `users.grant_admin`

### PUT `/api/users/<user_id>/mfa`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `users.set_mfa`

**Body (`UserMfaChange`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `mfa` | string (enum) | yes |  | one of `none`, `email`, `sms`, `push`, `otp` |

**Example** (`200`): `PUT /api/users/{{user_id}}/mfa`

Request body:

```json
{
  "mfa": "none"
}
```

Answer:

```json
{
  "data": {
    "client_id": "",
    "created_at": "2026-12-16T02:02:26.160642",
    "email": "pm1797400946062@postman.example.test",
    "failed_login_count": 0,
    "firstname": "Postman",
    "last_failed_login_at": null,
    "last_login_at": null,
    "lastname": "User",
    "locked": false,
    "locked_until": null,
    "mfa": "none",
    "otp_expiry": null,
    "phone": "",
    "role": "MANAGER",
    "status": "active",
    "tenant_id": "a",
    "updated_at": "2026-12-16T02:02:26.284727",
    "user_id": "users_87e21f149b91",
    "username": "pm1797400946062"
  },
  "message": "User updated"
}
```

### PUT `/api/users/<user_id>/revoke-admin`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `users.revoke_admin`

### POST `/api/users/<user_id>/revoke-sessions`

End every live session of a user (ADMIN+, rank rule).

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `users.revoke_sessions`

**Example** (`200`): `POST /api/users/{{user_id}}/revoke-sessions`

Answer:

```json
{
  "data": {
    "revoked": 0,
    "user_id": "users_87e21f149b91"
  },
  "message": "Sessions ended"
}
```

### PUT `/api/users/<user_id>/role`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `users.set_role`

**Body (`UserRoleChange`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `role` | string (enum) | yes |  | one of `VIEWER`, `MANAGER`, `ADMIN`, `SUPER_ADMIN` |

**Example** (`200`): `PUT /api/users/{{user_id}}/role`

Request body:

```json
{
  "role": "MANAGER"
}
```

Answer:

```json
{
  "data": {
    "client_id": "",
    "created_at": "2026-12-16T02:02:26.160642",
    "email": "pm1797400946062@postman.example.test",
    "failed_login_count": 0,
    "firstname": "Postman",
    "last_failed_login_at": null,
    "last_login_at": null,
    "lastname": "User",
    "locked": false,
    "locked_until": null,
    "mfa": "none",
    "otp_expiry": null,
    "phone": "",
    "role": "MANAGER",
    "status": "active",
    "tenant_id": "a",
    "updated_at": "2026-12-16T02:02:26.261998",
    "user_id": "users_87e21f149b91",
    "username": "pm1797400946062"
  },
  "message": "User updated"
}
```

### PUT `/api/users/<user_id>/status`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `users.set_status`

**Body (`UserStatusChange`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `status` | string (enum) | yes |  | one of `active`, `inactive`, `suspended`, `deleted` |

**Example** (`200`): `PUT /api/users/{{user_id}}/status`

Request body:

```json
{
  "status": "inactive"
}
```

Answer:

```json
{
  "data": {
    "client_id": "",
    "created_at": "2026-12-16T02:02:26.160642",
    "email": "pm1797400946062@postman.example.test",
    "failed_login_count": 0,
    "firstname": "Postman",
    "last_failed_login_at": null,
    "last_login_at": null,
    "lastname": "User",
    "locked": false,
    "locked_until": null,
    "mfa": "none",
    "otp_expiry": null,
    "phone": "",
    "role": "MANAGER",
    "status": "inactive",
    "tenant_id": "a",
    "updated_at": "2026-12-16T02:02:26.296129",
    "user_id": "users_87e21f149b91",
    "username": "pm1797400946062"
  },
  "message": "User updated"
}
```

### POST `/api/users/<user_id>/unlock`

Clear a locked-out user's login lock and failed-login counters (ADMIN+, rank rule).

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `users.unlock`

**Example** (`200`): `POST /api/users/{{user_id}}/unlock`

Answer:

```json
{
  "data": {
    "client_id": "",
    "created_at": "2026-12-16T02:02:26.160642",
    "email": "pm1797400946062@postman.example.test",
    "failed_login_count": 0,
    "firstname": "Postman",
    "last_failed_login_at": null,
    "last_login_at": null,
    "lastname": "User",
    "locked": false,
    "locked_until": null,
    "mfa": "none",
    "otp_expiry": null,
    "phone": "",
    "role": "MANAGER",
    "status": "inactive",
    "tenant_id": "a",
    "updated_at": "2026-12-16T02:02:26.296129",
    "user_id": "users_87e21f149b91",
    "username": "pm1797400946062"
  },
  "message": "User unlocked"
}
```

### POST `/api/users/bulk-create`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `users.bulk_create`

**Body: one object, or a list of objects, each:**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `firstname` | string | no |  | max 100 chars |
| `lastname` | string | no |  | max 100 chars |
| `first_name` | string | no |  | max 100 chars |
| `last_name` | string | no |  | max 100 chars |
| `email` | string | yes |  | max 254 chars; not blank |
| `phone` | string | no |  | max 40 chars |
| `username` | string | yes |  | not blank |
| `role` | string (enum) | no |  | one of `VIEWER`, `MANAGER`, `ADMIN`, `SUPER_ADMIN` |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `deleted` |
| `mfa` | string (enum) | no |  | one of `none`, `email`, `sms`, `push`, `otp` |
| `client_id` | string | no |  | max 100 chars |

### PUT `/api/users/bulk-update`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `users.bulk_update`

**Body: one object, or a list of objects, each (carries the key; optional `if_match`):**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `firstname` | string | no |  | max 100 chars |
| `lastname` | string | no |  | max 100 chars |
| `first_name` | string | no |  | max 100 chars |
| `last_name` | string | no |  | max 100 chars |
| `email` | string | no |  | max 254 chars |
| `phone` | string | no |  | max 40 chars |
| `user_id` | string | no |  |  |
| `role` | string (enum) | no |  | one of `VIEWER`, `MANAGER`, `ADMIN`, `SUPER_ADMIN` |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `deleted` |
| `mfa` | string (enum) | no |  | one of `none`, `email`, `sms`, `push`, `otp` |

### POST `/api/users/create`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `users.create`

**Body**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `firstname` | string | no |  | max 100 chars |
| `lastname` | string | no |  | max 100 chars |
| `first_name` | string | no |  | max 100 chars |
| `last_name` | string | no |  | max 100 chars |
| `email` | string | yes |  | max 254 chars; not blank |
| `phone` | string | no |  | max 40 chars |
| `username` | string | yes |  | not blank |
| `role` | string (enum) | no |  | one of `VIEWER`, `MANAGER`, `ADMIN`, `SUPER_ADMIN` |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `deleted` |
| `mfa` | string (enum) | no |  | one of `none`, `email`, `sms`, `push`, `otp` |
| `client_id` | string | no |  | max 100 chars |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `user_id` | string |
| `tenant_id` | string |
| `username` | string |
| `email` | string |
| `phone` | string |
| `firstname` | string |
| `lastname` | string |
| `client_id` | string |
| `role` | string |
| `status` | string |
| `mfa` | string |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `otp_expiry` | any JSON |
| `last_login_at` | any JSON |
| `last_failed_login_at` | any JSON |
| `failed_login_count` | any JSON |
| `locked_until` | any JSON |
| `locked` | any JSON |

**Example** (`201`): `POST /api/users/create`

Request body:

```json
{
  "email": "pm1797400946062@postman.example.test",
  "mfa": "none",
  "role": "VIEWER",
  "username": "pm1797400946062"
}
```

Answer:

```json
{
  "data": {
    "client_id": "",
    "created_at": "2026-12-16T02:02:26.160642",
    "email": "pm1797400946062@postman.example.test",
    "failed_login_count": 0,
    "firstname": "",
    "last_failed_login_at": null,
    "last_login_at": null,
    "lastname": "",
    "locked": false,
    "locked_until": null,
    "mfa": "none",
    "otp_expiry": null,
    "phone": "",
    "role": "VIEWER",
    "status": "active",
    "tenant_id": "a",
    "updated_at": "2026-12-16T02:02:26.160649",
    "user_id": "users_87e21f149b91",
    "username": "pm1797400946062"
  },
  "message": "User created"
}
```

**Example error** (`400`): `POST /api/users/create`

Request body:

```json
{}
```

Answer:

```json
{
  "data": null,
  "message": "payload is required"
}
```

### POST `/api/users/forgot-password`

- **Who can call it:** console key (no session).
- **Operation id:** `users.forgot_password`

**Body (`ForgotPassword`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `tenant_slug` | string | yes |  | max 100 chars; not blank |
| `username` | string | yes |  | max 200 chars; not blank |

**Example** (`200`): `POST /api/users/forgot-password`

Request body:

```json
{
  "tenant_slug": "a",
  "username": "pmstaff"
}
```

Answer:

```json
{
  "data": null,
  "message": "If that account exists, a reset code has been sent to its email"
}
```

### POST `/api/users/login`

- **Who can call it:** console key (no session).
- **Operation id:** `users.login`

**Body (`Login`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `tenant_slug` | string | yes |  | max 100 chars; not blank |
| `username` | string | yes |  | max 200 chars; not blank |
| `password` | string | yes |  | max 1024 chars; not blank |

**Example** (`200`): `POST /api/users/login`

Request body:

```json
{
  "password": "<redacted>",
  "tenant_slug": "a",
  "username": "pmstaff"
}
```

Answer:

```json
{
  "data": {
    "access_token": "<redacted>",
    "expires_at": "2026-12-16T02:32:04",
    "mfa_required": false,
    "tenant": {
      "config_version": 7,
      "slug": "a",
      "tenant_id": "a"
    },
    "user": {
      "client_id": "",
      "created_at": "2026-12-16T02:01:56.821975",
      "email": "pmstaff@a.example.test",
      "failed_login_count": 0,
      "firstname": "",
      "last_failed_login_at": null,
      "last_login_at": "2026-12-16T02:02:04",
      "lastname": "",
      "locked": false,
      "locked_until": null,
      "mfa": "none",
      "otp_expiry": null,
      "phone": "",
      "role": "MANAGER",
      "status": "active",
      "tenant_id": "a",
      "updated_at": "2026-12-16T02:01:57.289376",
      "user_id": "users_95ab7ac36ab5",
      "username": "pmstaff"
    }
  },
  "message": "Login successful"
}
```

**Example error** (`401`): `POST /api/users/login`

Request body:

```json
{
  "password": "<redacted>",
  "tenant_slug": "a",
  "username": "pmstaff"
}
```

Answer:

```json
{
  "data": null,
  "message": "Invalid username or password"
}
```

### POST `/api/users/logout`

End this session. Idempotent: a missing, expired or already-ended token still answers 200.

- **Who can call it:** console key + bearer token (a dead token still succeeds).
- **Operation id:** `users.logout`

**Example** (`200`): `POST /api/users/logout`

Answer:

```json
{
  "data": null,
  "message": "Logged out successfully"
}
```

### GET `/api/users/password-rules`

The password rules (lengths and reason codes), so pre-login forms need not copy the numbers.

- **Who can call it:** console key (no session).
- **Operation id:** `users.password_rules`

**Example** (`200`): `GET /api/users/password-rules`

Answer:

```json
{
  "data": {
    "max_length": 128,
    "min_length": 12,
    "reasons": [
      "too_short",
      "..."
    ]
  },
  "message": "Password rules"
}
```

### POST `/api/users/resend-otp`

- **Who can call it:** console key (no session).
- **Operation id:** `users.resend_otp`

**Body (`ResendOtp`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `challenge_token` | string | yes |  | max 1024 chars; not blank |

### POST `/api/users/reset-password`

- **Who can call it:** console key (no session).
- **Operation id:** `users.reset_password`

**Body (`ResetPassword`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `tenant_slug` | string | yes |  | max 100 chars; not blank |
| `username` | string | yes |  | max 200 chars; not blank |
| `reset_code` | string | yes |  | max 1024 chars; not blank |
| `new_password` | string | no |  | max 1024 chars; not blank |
| `confirm_password` | string | no |  | max 1024 chars; not blank |
| `password` | string | no |  | max 1024 chars; not blank |
| `confirmPassword` | string | no |  | max 1024 chars; not blank |

### POST `/api/users/token/refresh`

Extend the session when within the refresh window; never past the absolute cap.

- **Who can call it:** console key + staff bearer token.
- **Operation id:** `users.refresh_token`

**Example** (`200`): `POST /api/users/token/refresh`

Answer:

```json
{
  "data": {
    "expires_at": "2026-12-16T02:32:19"
  },
  "message": "Session active"
}
```

### POST `/api/users/update-password`

Change the signed-in user's own password. Their other sessions end.

- **Who can call it:** console key + staff bearer token.
- **Operation id:** `users.update_password`

**Body (`UpdatePassword`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `current_password` | string | yes |  | max 1024 chars; not blank |
| `new_password` | string | yes |  | max 1024 chars; not blank |

### PUT `/api/users/update/<user_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `users.update`

**Body (partial: send only what changes)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `firstname` | string | no |  | max 100 chars |
| `lastname` | string | no |  | max 100 chars |
| `first_name` | string | no |  | max 100 chars |
| `last_name` | string | no |  | max 100 chars |
| `email` | string | no |  | max 254 chars |
| `phone` | string | no |  | max 40 chars |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `user_id` | string |
| `tenant_id` | string |
| `username` | string |
| `email` | string |
| `phone` | string |
| `firstname` | string |
| `lastname` | string |
| `client_id` | string |
| `role` | string |
| `status` | string |
| `mfa` | string |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `otp_expiry` | any JSON |
| `last_login_at` | any JSON |
| `last_failed_login_at` | any JSON |
| `failed_login_count` | any JSON |
| `locked_until` | any JSON |
| `locked` | any JSON |

**Example** (`200`): `PUT /api/users/update/{{user_id}}`

Request body:

```json
{
  "firstname": "Postman",
  "lastname": "User"
}
```

Answer:

```json
{
  "data": {
    "client_id": "",
    "created_at": "2026-12-16T02:02:26.160642",
    "email": "pm1797400946062@postman.example.test",
    "failed_login_count": 0,
    "firstname": "Postman",
    "last_failed_login_at": null,
    "last_login_at": null,
    "lastname": "User",
    "locked": false,
    "locked_until": null,
    "mfa": "none",
    "otp_expiry": null,
    "phone": "",
    "role": "VIEWER",
    "status": "active",
    "tenant_id": "a",
    "updated_at": "2026-12-16T02:02:26.238332",
    "user_id": "users_87e21f149b91",
    "username": "pm1797400946062"
  },
  "message": "User updated"
}
```

### POST `/api/users/verify-otp`

- **Who can call it:** console key (no session).
- **Operation id:** `users.verify_otp`

**Body (`VerifyOtp`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `challenge_token` | string | yes |  | max 1024 chars; not blank |
| `otp` | string | yes |  | max 1024 chars; not blank |

**Example** (`200`): `POST /api/users/verify-otp`

Request body:

```json
{
  "challenge_token": "<redacted>",
  "otp": "<redacted>"
}
```

Answer:

```json
{
  "data": {
    "access_token": "<redacted>",
    "expires_at": "2026-12-16T02:32:19",
    "mfa_required": false,
    "redirect": "/dashboard",
    "tenant": {
      "config_version": 1,
      "slug": "ops",
      "tenant_id": "ops"
    },
    "user": {
      "client_id": "",
      "created_at": "2026-12-16T02:01:57.906568",
      "email": "pmoperator@ops.example.test",
      "failed_login_count": 0,
      "firstname": "",
      "last_failed_login_at": null,
      "last_login_at": "2026-12-16T02:02:19",
      "lastname": "",
      "locked": false,
      "locked_until": null,
      "mfa": "none",
      "otp_expiry": null,
      "phone": "",
      "role": "SUPER_ADMIN",
      "status": "active",
      "tenant_id": "ops",
      "updated_at": "2026-12-16T02:02:19.389060",
      "user_id": "users_8f729e905a56",
      "username": "pmoperator"
    }
  },
  "message": "OTP challenge passed"
}
```


## Tenant information (console login page)

**Branding.** A tenant's branding is its own record (one per tenant), delivered with the tenant's information. Only Nahoana operators change it (`scripts/tenant_branding.py`); **no route lets a tenant, or any API key, write it.** A tenant with no record reads as the defaults.

- `GET /api/tenants/current` answers `branding` (every set field, unset ones omitted), `public_mode` (`generic` or `full`) and **`branding_customized`** (`false` until an operator has written a branding value; the console shows its own default theme while it is `false`).
- `GET /api/tenants/public/<slug>` (before sign-in) answers `public_mode` and, **only when it is `full`**, the `branding` block; for a `generic` tenant (the default for every new tenant) `branding` is `null` and the console uses its own default theme and logo. An unknown or suspended slug is the same `404`.
- Every branding change moves the tenant's `config_version`, so `X-Tenant-Config-Version` changes and the console refetches.

| Field | Type | Used for |
|---|---|---|
| `logo_url` | https URL | logo in emails and the console |
| `login_hero_url` | https URL | image on the console sign-in page |
| `tagline` | text, no `<`, `>` or `"` | email and console footers |
| `primary_color`, `light_color`, `background_color` | `#rrggbb` | headers, buttons and totals; table headers, footers and rules; page background. Defaults `#b5581a`, `#fdf0e4`, `#fdf6ee` |
| `accent_color`, `surface_color`, `ink_color`, `sidebar_color`, `sidebar_ink_color` | `#rrggbb` | console only: secondary actions, cards and panels, main text, navigation background, navigation text and icons |
| `logo_dark_url`, `favicon_url`, `welcome_image_url` | https URL | console only: logo for dark backgrounds, browser tab icon, dashboard banner |
| `font` | `system` or `inter` | console only; the console owns the CSS for each, a tenant never supplies a font name or URL |
| `preset` | 1 to 40 characters of `a-z`, `0-9`, `-` | informational: the palette the tenant started from |

**Emails use `logo_url`, `login_hero_url`, `tagline` and the three original colours only**; the other fields are for the console and change nothing in an email. `public_mode` is a separate field, reported beside the `branding` block, not inside it.

**Operating settings.** `GET /api/tenants/current/settings` (VIEWER and above, or the tenant admin key) answers `{config_version, settings: {...}}` with the operating sections the console reads instead of environment variables. A **VIEWER** (and MANAGER) reads only `sender` and `sender_verified` of `email` (which address mail is sent from; no groups or switches), plus `tax`, `delivery`, `partial_payment`, `inventory`, `links`, `board`, `prep_sheet`, `markets` and `payments` (gateways, Square environment and location id). An **ADMIN** session, and the tenant admin key, also read the whole `email` section (groups and confirmation switches too), `urls`, `api_access`, `cache` and `limits`. Never a secret: gateway tokens are in Parameter Store (test: `<test SSM prefix>/<tenant_id>/<gateway>`, prod: `<prod SSM prefix>/<tenant_id>/<gateway>`). `config_version` changes on every tenant save, so refetch when `X-Tenant-Config-Version` moves. Read only; settings are still written by operators.

Mounted at `/api/tenants` (`/api/v1/tenants` is the same route).

### GET `/api/tenants/current`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `tenants.current`

**Example** (`200`): `GET /api/tenants/current`

Answer:

```json
{
  "data": {
    "branding": {
      "background_color": "#fdf6ee",
      "light_color": "#fdf0e4",
      "primary_color": "#b5581a"
    },
    "branding_customized": false,
    "config_version": 7,
    "features": {
      "bulk_order_status": false,
      "customization": true,
      "inventory": true,
      "market_hours": false,
      "multi_category": true,
      "order_board": false,
      "order_calendar": false,
      "order_self_service_mode": "pay_only",
      "partial_payment": true,
      "payment_due_dates": true,
      "prep_sheet": false,
      "shared_customization_groups": true,
      "sort_order": true,
      "store_credit": false,
      "waitlist": false
    },
    "locale": {
      "country": "CA",
      "currency": "CAD",
      "locales": [
        "en-CA"
      ],
      "timezone": "UTC"
    },
    "name": "Tenant A",
    "public_mode": "generic",
    "slug": "a",
    "status": "active",
    "store": {
      "email": "hello@a.example.test",
      "name": "Tenant A",
      "phone": "+1-506-555-0100",
      "website": null
    },
    "support_access": [
      {
        "id": "nahoana-support",
        "name": "Nahoana Support"
      }
    ],
    "tenant_id": "a"
  },
  "message": "Workspace settings"
}
```

**Example error** (`401`): `GET /api/tenants/current`

Answer:

```json
{
  "data": null,
  "error_code": "SESSION_REQUIRED",
  "message": "A session is required"
}
```

### GET `/api/tenants/current/settings`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `tenants.current_settings`

### GET `/api/tenants/public/<slug>`

- **Who can call it:** console key (no session).
- **Operation id:** `tenants.public`

**Example** (`200`): `GET /api/tenants/public/{{tenant_slug}}`

Answer:

```json
{
  "data": {
    "branding": null,
    "config_version": 9,
    "locale": {
      "country": "CA",
      "currency": "CAD",
      "locales": [
        "en-CA"
      ],
      "timezone": "UTC"
    },
    "name": "Tenant A",
    "public_mode": "generic",
    "slug": "a",
    "tenant_id": "a"
  },
  "message": "Workspace found"
}
```

**Example error** (`404`): `GET /api/tenants/public/no-such-workspace`

Answer:

```json
{
  "data": null,
  "message": "Workspace not found"
}
```


## Clients

**Duplicates and merging.** `GET /api/clients/id/<id>` returns a `duplicate_hint` (`{client_id, match_reason: email|phone|both}`) when another active client shares the email or phone. `GET /api/clients/<id>/merge-preview?secondary_id=a&secondary_id=b` (repeatable, or comma-separated) returns per-record counts and `safe_to_merge`, plus `all_safe`. `POST /api/clients/<id>/merge` `{secondary_ids: [...]}` (legacy single `secondary_id` still accepted) moves the secondaries' orders, invoices and payments to the primary: every secondary is validated before anything is written (same email or phone required), a failed write rolls the moved records back, and the secondaries are kept with `status: merged` and `merged_into` for audit. `GET /api/clients/list` hides merged clients unless `?include_merged=true` (or `?status=merged`).

**Addresses** are never geocoded for clients (billing address is financial only). `billing_address` is required on create.

**Store credit** (feature `store_credit`): `POST /api/clients/<client_id>/credit` issues credit to a client and `POST /api/payments/redeem-credit` spends it on an invoice; each writes its own ledger entry. With the feature off they answer `403 FEATURE_DISABLED`.

Mounted at `/api/clients` (`/api/v1/clients` is the same route).

### POST `/api/clients/<client_id>/add-note`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `clients.add_note`

**Body (`AddNote`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `note` | string | no |  | max 5000 chars; not blank |
| `notes` | object | no |  |  |
| `notes.note` | string | yes |  | max 5000 chars; not blank |

**Example** (`200`): `POST /api/clients/{{client_id}}/add-note`

Request body:

```json
{
  "notes": {
    "note": "Allergic to nuts"
  }
}
```

Answer:

```json
{
  "data": {
    "billing_address": {
      "address_id": "address_68d22fff7bf4",
      "civic_number": "152",
      "country": "Canada",
      "geocode_source": "",
      "latitude": "",
      "longitude": "",
      "postal_code": "E2K 0G2",
      "province": "NB",
      "street_name": "Arlington Cres",
      "town": "Saint John"
    },
    "billing_same_as_delivery": false,
    "client_id": "clients_b05f3ebf81ac",
    "client_type": "individual",
    "created_at": "2026-12-16T02:02:07.117449",
    "credit_balance": "0",
    "email": "alice.1797400927109@example.test",
    "first_name": "Alice",
    "last_name": "Alpha",
    "merged_into": null,
    "notes": [
      {
        "created_at": "2026-12-16T02:02:07.117463",
        "note": "Client record created",
        "updated_at": "2026-12-16T02:02:07.117465",
        "user_id": ""
      },
      "..."
    ],
    "phone_number": "5065550101",
    "status": "active",
    "updated_at": "2026-12-16T02:02:07.878087"
  },
  "message": "client note added"
}
```

### PUT `/api/clients/<client_id>/add-note`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `clients.add_note`

**Body (`AddNote`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `note` | string | no |  | max 5000 chars; not blank |
| `notes` | object | no |  |  |
| `notes.note` | string | yes |  | max 5000 chars; not blank |

**Example** (`200`): `PUT /api/clients/{{client_id}}/add-note`

Request body:

```json
{
  "note": "Prefers email contact"
}
```

Answer:

```json
{
  "data": {
    "billing_address": {
      "address_id": "address_68d22fff7bf4",
      "civic_number": "152",
      "country": "Canada",
      "geocode_source": "",
      "latitude": "",
      "longitude": "",
      "postal_code": "E2K 0G2",
      "province": "NB",
      "street_name": "Arlington Cres",
      "town": "Saint John"
    },
    "billing_same_as_delivery": false,
    "client_id": "clients_b05f3ebf81ac",
    "client_type": "individual",
    "created_at": "2026-12-16T02:02:07.117449",
    "credit_balance": "0",
    "email": "alice.1797400927109@example.test",
    "first_name": "Alice",
    "last_name": "Alpha",
    "merged_into": null,
    "notes": [
      {
        "created_at": "2026-12-16T02:02:07.117463",
        "note": "Client record created",
        "updated_at": "2026-12-16T02:02:07.117465",
        "user_id": ""
      },
      "..."
    ],
    "phone_number": "5065550101",
    "status": "active",
    "updated_at": "2026-12-16T02:02:07.833834"
  },
  "message": "client note added"
}
```

**Example error** (`400`): `PUT /api/clients/{{client_id}}/add-note`

Request body:

```json
{}
```

Answer:

```json
{
  "data": null,
  "message": "No note provided"
}
```

### POST `/api/clients/<client_id>/credit`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `clients.issue_credit`

**Example error** (`403`): `POST /api/clients/{{client_id}}/credit`

Request body:

```json
{
  "amount": "25.00",
  "reason": "Goodwill credit",
  "valid_until": "2027-06-14T23:59:59"
}
```

Answer:

```json
{
  "data": null,
  "error_code": "FEATURE_DISABLED",
  "message": "The store credit feature is not enabled for this workspace"
}
```

### POST `/api/clients/<client_id>/merge`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `clients.merge`

**Body (`MergeRequest`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `primary_id` | string | no |  | max 64 chars |
| `secondary_ids` | string[] | no |  | max 100 entries |
| `secondary_id` | string | no |  | max 64 chars |
| `confirm` | boolean | yes |  |  |

**Example** (`200`): `POST /api/clients/{{client_id}}/merge`

Request body:

```json
{
  "confirm": true,
  "secondary_ids": [
    "clients_a19c55efad53"
  ]
}
```

Answer:

```json
{
  "data": {
    "invoices_moved": 0,
    "orders_moved": 0,
    "payments_moved": 0,
    "primary_id": "clients_b05f3ebf81ac",
    "secondary_ids": [
      "clients_a19c55efad53"
    ]
  },
  "message": "Accounts merged successfully"
}
```

**Example error** (`400`): `POST /api/clients/{{client_id}}/merge`

Request body:

```json
{
  "secondary_ids": [
    "clients_a19c55efad53"
  ]
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "REQUIRED",
        "field": "confirm",
        "message": "is required"
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### GET `/api/clients/<client_id>/merge-preview`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `clients.merge_preview`

**Example** (`200`): `GET /api/clients/{{client_id}}/merge-preview`

Answer:

```json
{
  "data": {
    "all_safe": true,
    "primary": {
      "billing_address": {
        "address_id": "address_68d22fff7bf4",
        "civic_number": "152",
        "country": "Canada",
        "geocode_source": "",
        "latitude": "",
        "longitude": "",
        "postal_code": "E2K 0G2",
        "province": "NB",
        "street_name": "Arlington Cres",
        "town": "Saint John"
      },
      "billing_same_as_delivery": false,
      "client_id": "clients_b05f3ebf81ac",
      "client_type": "individual",
      "created_at": "2026-12-16T02:02:07.117449",
      "credit_balance": "0",
      "email": "alice.1797400927109@example.test",
      "first_name": "Alice",
      "last_name": "Alpha",
      "notes": [
        "{...}",
        "..."
      ],
      "phone_number": "5065550101",
      "status": "active",
      "tenant_id": "a",
      "updated_at": "2026-12-16T02:02:07.878087"
    },
    "primary_invoice_count": 0,
    "primary_order_count": 0,
    "secondaries": [
      {
        "client": "{...}",
        "invoice_count": 0,
        "match_reason": "phone",
        "order_count": 0,
        "safe_to_merge": true
      }
    ]
  },
  "message": "Merge preview ready"
}
```

**Example error** (`400`): `GET /api/clients/{{client_id}}/merge-preview`

Answer:

```json
{
  "data": null,
  "message": "At least one secondary_id query param is required"
}
```

### GET `/api/clients/<field>/<value>`

The one read route. `field` and `value` come from the URL, or are fixed by an alias; `/list` is the
alias with neither: every record, through the same filters, order and paging.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Same view also at:** `/api/clients/email/<value>`, `/api/clients/id/<value>`, `/api/clients/list`, `/api/clients/phone_number/<value>`, `/api/clients/status/<value>`
- **Operation id:** `clients.find`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `first_name`, `last_name`, `email`, `phone_number` |
| `status` | exact-match filter on `status` |
| `client_type` | exact-match filter on `client_type` |
| `sort` | one of `first_name`, `last_name`, `email`, `created_at`, `status` |
| `order` | `asc` (default) or `desc` |
| `include_merged` | `true`: also list clients that were merged into another (hidden by default) |
| `exact` | `true`: an exact match on the looked-up value instead of a contains match (`1`, `true`, `yes`) |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `first_name` | any JSON |
| `last_name` | any JSON |
| `email` | any JSON |
| `phone_number` | any JSON |
| `billing_address` | any JSON |
| `client_id` | any JSON |
| `billing_same_as_delivery` | any JSON |
| `client_type` | any JSON |
| `status` | any JSON |
| `notes` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `merged_into` | any JSON |
| `credit_balance` | any JSON |

**Example** (`200`): `GET /api/clients/id/{{client_id}}`

Answer:

```json
{
  "data": {
    "billing_address": {
      "address_id": "address_68d22fff7bf4",
      "civic_number": "152",
      "country": "Canada",
      "geocode_source": "",
      "latitude": "",
      "longitude": "",
      "postal_code": "E2K 0G2",
      "province": "NB",
      "street_name": "Arlington Cres",
      "town": "Saint John"
    },
    "billing_same_as_delivery": false,
    "client_id": "clients_b05f3ebf81ac",
    "client_type": "individual",
    "created_at": "2026-12-16T02:02:07.117449",
    "credit_balance": "0",
    "duplicate_hint": {
      "client_id": "clients_0b09cf660619",
      "match_reason": "phone"
    },
    "email": "alice.1797400927109@example.test",
    "first_name": "Alice",
    "last_name": "Alpha",
    "merged_into": null,
    "notes": [
      {
        "created_at": "2026-12-16T02:02:07.117463",
        "note": "Client record created",
        "updated_at": "2026-12-16T02:02:07.117465",
        "user_id": ""
      }
    ],
    "phone_number": "5065550101",
    "status": "active",
    "updated_at": "2026-12-16T02:02:07.121834"
  },
  "message": "Client retrieved"
}
```

**Example error** (`400`): `GET /api/clients/status/banana`

Answer:

```json
{
  "data": null,
  "message": "Invalid status"
}
```

### POST `/api/clients/create`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `clients.create`

**Body**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `first_name` | string | yes |  | max 120 chars; not blank |
| `last_name` | string | yes |  | max 120 chars; not blank |
| `email` | email | yes |  | max 254 chars |
| `phone_number` | phone number | yes |  | max 20 chars |
| `billing_address` | object | yes |  |  |
| `billing_address.address_id` | string | no |  | max 64 chars; null allowed |
| `billing_address.civic_number` | string | yes |  | max 30 chars; not blank |
| `billing_address.street_name` | string | yes |  | max 120 chars; not blank |
| `billing_address.town` | string | yes |  | max 120 chars; not blank |
| `billing_address.province` | string | yes |  | max 120 chars; not blank |
| `billing_address.postal_code` | string | yes |  | max 20 chars; not blank |
| `billing_address.country` | string | no |  | max 120 chars; null allowed |
| `billing_address.latitude` | string | no |  | null allowed |
| `billing_address.longitude` | string | no |  | null allowed |
| `billing_address.geocode_source` | string | no |  | max 20 chars; null allowed |
| `billing_same_as_delivery` | boolean | no |  |  |
| `client_type` | string (enum) | no |  | one of `individual`, `business`, `organization`, `government` |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `deleted` |
| `notes` | Notes | no |  |  |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `first_name` | any JSON |
| `last_name` | any JSON |
| `email` | any JSON |
| `phone_number` | any JSON |
| `billing_address` | any JSON |
| `client_id` | any JSON |
| `billing_same_as_delivery` | any JSON |
| `client_type` | any JSON |
| `status` | any JSON |
| `notes` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `merged_into` | any JSON |
| `credit_balance` | any JSON |

**Example** (`201`): `POST /api/clients/create`

Request body:

```json
{
  "billing_address": {
    "civic_number": "152",
    "country": "Canada",
    "postal_code": "E2K 0G2",
    "province": "NB",
    "street_name": "Arlington Cres",
    "town": "Saint John"
  },
  "client_type": "individual",
  "email": "alice.1797400927109@example.test",
  "first_name": "Alice",
  "last_name": "Alpha",
  "phone_number": "5065550101"
}
```

Answer:

```json
{
  "data": {
    "billing_address": {
      "address_id": "address_68d22fff7bf4",
      "civic_number": "152",
      "country": "Canada",
      "geocode_source": "",
      "latitude": "",
      "longitude": "",
      "postal_code": "E2K 0G2",
      "province": "NB",
      "street_name": "Arlington Cres",
      "town": "Saint John"
    },
    "billing_same_as_delivery": false,
    "client_id": "clients_b05f3ebf81ac",
    "client_type": "individual",
    "created_at": "2026-12-16T02:02:07.117449",
    "credit_balance": "0",
    "email": "alice.1797400927109@example.test",
    "first_name": "Alice",
    "last_name": "Alpha",
    "merged_into": null,
    "notes": [
      {
        "created_at": "2026-12-16T02:02:07.117463",
        "note": "Client record created",
        "updated_at": "2026-12-16T02:02:07.117465",
        "user_id": ""
      }
    ],
    "phone_number": "5065550101",
    "status": "active",
    "updated_at": "2026-12-16T02:02:07.121834"
  },
  "message": "Client created successfully"
}
```

**Example error** (`400`): `POST /api/clients/create`

Request body:

```json
{
  "first_name": "x"
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "REQUIRED",
        "field": "last_name",
        "message": "is required"
      },
      "..."
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### GET `/api/clients/get/by/<action>/<action_value>`

Deprecated: one client by id, email or phone (a merged one last). Use GET /email/<v>, /phone_number/<v>, /id/<v>.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `clients.get_by`

**Example** (`200`): `GET /api/clients/get/by/id/{{client_id}}`

Answer:

```json
{
  "data": {
    "billing_address": {
      "address_id": "address_68d22fff7bf4",
      "civic_number": "152",
      "country": "Canada",
      "geocode_source": "",
      "latitude": "",
      "longitude": "",
      "postal_code": "E2K 0G2",
      "province": "NB",
      "street_name": "Arlington Cres",
      "town": "Saint John"
    },
    "billing_same_as_delivery": false,
    "client_id": "clients_b05f3ebf81ac",
    "client_type": "individual",
    "created_at": "2026-12-16T02:02:07.117449",
    "credit_balance": "0",
    "email": "alice.1797400927109@example.test",
    "first_name": "Alice",
    "last_name": "Alpha",
    "merged_into": null,
    "notes": [
      {
        "created_at": "2026-12-16T02:02:07.117463",
        "note": "Client record created",
        "updated_at": "2026-12-16T02:02:07.117465",
        "user_id": ""
      }
    ],
    "phone_number": "5065550101",
    "status": "active",
    "updated_at": "2026-12-16T02:02:07.121834"
  },
  "message": "client record successfully fetched"
}
```

**Example error** (`400`): `GET /api/clients/get/by/shoe/1`

Answer:

```json
{
  "data": null,
  "message": "Invalid action specified"
}
```

### POST `/api/clients/update/<client_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `clients.update`

**Body (partial: send only what changes)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `first_name` | string | no |  | max 120 chars; not blank |
| `last_name` | string | no |  | max 120 chars; not blank |
| `email` | email | no |  | max 254 chars |
| `phone_number` | phone number | no |  | max 20 chars |
| `billing_address` | object | no |  |  |
| `billing_address.address_id` | string | no |  | max 64 chars; null allowed |
| `billing_address.civic_number` | string | yes |  | max 30 chars; not blank |
| `billing_address.street_name` | string | yes |  | max 120 chars; not blank |
| `billing_address.town` | string | yes |  | max 120 chars; not blank |
| `billing_address.province` | string | yes |  | max 120 chars; not blank |
| `billing_address.postal_code` | string | yes |  | max 20 chars; not blank |
| `billing_address.country` | string | no |  | max 120 chars; null allowed |
| `billing_address.latitude` | string | no |  | null allowed |
| `billing_address.longitude` | string | no |  | null allowed |
| `billing_address.geocode_source` | string | no |  | max 20 chars; null allowed |
| `billing_same_as_delivery` | boolean | no |  |  |
| `client_type` | string (enum) | no |  | one of `individual`, `business`, `organization`, `government` |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `deleted` |
| `notes` | Notes | no |  |  |
| `client_id` | string | no |  |  |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `first_name` | any JSON |
| `last_name` | any JSON |
| `email` | any JSON |
| `phone_number` | any JSON |
| `billing_address` | any JSON |
| `client_id` | any JSON |
| `billing_same_as_delivery` | any JSON |
| `client_type` | any JSON |
| `status` | any JSON |
| `notes` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `merged_into` | any JSON |
| `credit_balance` | any JSON |

**Example** (`200`): `POST /api/clients/update/{{client_id}}`

Request body:

```json
{
  "last_name": "Alpha"
}
```

Answer:

```json
{
  "data": {
    "billing_address": {
      "address_id": "address_68d22fff7bf4",
      "civic_number": "152",
      "country": "Canada",
      "geocode_source": "",
      "latitude": "",
      "longitude": "",
      "postal_code": "E2K 0G2",
      "province": "NB",
      "street_name": "Arlington Cres",
      "town": "Saint John"
    },
    "billing_same_as_delivery": false,
    "client_id": "clients_b05f3ebf81ac",
    "client_type": "individual",
    "created_at": "2026-12-16T02:02:07.117449",
    "credit_balance": "0",
    "email": "alice.1797400927109@example.test",
    "first_name": "Alicia",
    "last_name": "Alpha",
    "merged_into": null,
    "notes": [
      {
        "created_at": "2026-12-16T02:02:07.117463",
        "note": "Client record created",
        "updated_at": "2026-12-16T02:02:07.117465",
        "user_id": ""
      }
    ],
    "phone_number": "5065550101",
    "status": "active",
    "updated_at": "2026-12-16T02:02:07.688158"
  },
  "message": "Client updated successfully"
}
```

### PUT `/api/clients/update/<client_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `clients.update`

**Body (partial: send only what changes)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `first_name` | string | no |  | max 120 chars; not blank |
| `last_name` | string | no |  | max 120 chars; not blank |
| `email` | email | no |  | max 254 chars |
| `phone_number` | phone number | no |  | max 20 chars |
| `billing_address` | object | no |  |  |
| `billing_address.address_id` | string | no |  | max 64 chars; null allowed |
| `billing_address.civic_number` | string | yes |  | max 30 chars; not blank |
| `billing_address.street_name` | string | yes |  | max 120 chars; not blank |
| `billing_address.town` | string | yes |  | max 120 chars; not blank |
| `billing_address.province` | string | yes |  | max 120 chars; not blank |
| `billing_address.postal_code` | string | yes |  | max 20 chars; not blank |
| `billing_address.country` | string | no |  | max 120 chars; null allowed |
| `billing_address.latitude` | string | no |  | null allowed |
| `billing_address.longitude` | string | no |  | null allowed |
| `billing_address.geocode_source` | string | no |  | max 20 chars; null allowed |
| `billing_same_as_delivery` | boolean | no |  |  |
| `client_type` | string (enum) | no |  | one of `individual`, `business`, `organization`, `government` |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `deleted` |
| `notes` | Notes | no |  |  |
| `client_id` | string | no |  |  |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `first_name` | any JSON |
| `last_name` | any JSON |
| `email` | any JSON |
| `phone_number` | any JSON |
| `billing_address` | any JSON |
| `client_id` | any JSON |
| `billing_same_as_delivery` | any JSON |
| `client_type` | any JSON |
| `status` | any JSON |
| `notes` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `merged_into` | any JSON |
| `credit_balance` | any JSON |

**Example** (`200`): `PUT /api/clients/update/{{client_id}}`

Request body:

```json
{
  "client_type": "individual",
  "first_name": "Alicia"
}
```

Answer:

```json
{
  "data": {
    "billing_address": {
      "address_id": "address_68d22fff7bf4",
      "civic_number": "152",
      "country": "Canada",
      "geocode_source": "",
      "latitude": "",
      "longitude": "",
      "postal_code": "E2K 0G2",
      "province": "NB",
      "street_name": "Arlington Cres",
      "town": "Saint John"
    },
    "billing_same_as_delivery": false,
    "client_id": "clients_b05f3ebf81ac",
    "client_type": "individual",
    "created_at": "2026-12-16T02:02:07.117449",
    "credit_balance": "0",
    "email": "alice.1797400927109@example.test",
    "first_name": "Alicia",
    "last_name": "Alpha",
    "merged_into": null,
    "notes": [
      {
        "created_at": "2026-12-16T02:02:07.117463",
        "note": "Client record created",
        "updated_at": "2026-12-16T02:02:07.117465",
        "user_id": ""
      }
    ],
    "phone_number": "5065550101",
    "status": "active",
    "updated_at": "2026-12-16T02:02:07.641337"
  },
  "message": "Client updated successfully"
}
```

**Example error** (`412`): `PUT /api/clients/update/{{client_id}}`

Request body:

```json
{
  "first_name": "never"
}
```

Answer:

```json
{
  "data": {
    "current": {
      "billing_address": {
        "address_id": "address_68d22fff7bf4",
        "civic_number": "152",
        "country": "Canada",
        "geocode_source": "",
        "latitude": "",
        "longitude": "",
        "postal_code": "E2K 0G2",
        "province": "NB",
        "street_name": "Arlington Cres",
        "town": "Saint John"
      },
      "billing_same_as_delivery": false,
      "client_id": "clients_b05f3ebf81ac",
      "client_type": "individual",
      "created_at": "2026-12-16T02:02:07.117449",
      "credit_balance": "0",
      "email": "alice.1797400927109@example.test",
      "first_name": "Alice",
      "last_name": "Alpha",
      "merged_into": null,
      "notes": [
        "{...}"
      ],
      "phone_number": "5065550101",
      "status": "active",
      "updated_at": "2026-12-16T02:02:07.726034"
    },
    "current_etag": "\"2026-12-16T02:02:07.726034\""
  },
  "error_code": "VERSION_CONFLICT",
  "message": "This client was changed by someone else: reload it and try again"
}
```


## Items

**Options and prices.** An item has `options[]` (size or box variants); an order line names an `option_id`. Option fields include `price`, `status`, `sort_order`, `capacity` and the stock fields. `Item.options` always comes back sorted by `sort_order`; a new option is appended after the last one when `sort_order` is omitted. `is_taxable` of an order line is inherited from the item master, never from the payload.

**Categories.** `category_id` is the item's main category; with the `multi_category` feature an item may list several in `category_ids`. Every category named (`category_id`, `category_ids[]`) must exist: an unknown one is `404` (a `category_id` already stored on an item is not re-checked unless it is changed). `sort_order` (feature `sort_order`, on by default) is meaningful within one category.

**Availability.** `is_available` (orderable now) is independent of `is_front_visible` (shown on the storefront) and of stock. `?available=true|false` and `?front_visible=true|false` filter lists. An item with `is_available: false` cannot be added to an order (`422 ITEM_UNAVAILABLE`), with the inventory feature on or off; a restock never switches it back on.

**Customization groups** (feature `customization`, on by default): pick-your-own boxes. A group (`type` `slot_fill` or `multi_select`) holds `choices[]`; a choice may add a `price_modifier`. When the selected option has `capacity`, the quantities chosen in a group must add up to exactly that capacity. A required group must be answered. Unknown or inactive groups or choices are refused. An order line's `customizations[]` are `{customization_group_id, selections: [{choice_id, quantity}]}`; the order stores a frozen snapshot (names included) and prices the line as `option.price + sum(price_modifier x quantity)`. Groups shared between items or categories need `shared_customization_groups`; the library is under "Customization groups".

**Stock** (feature `inventory`). Per option: `track_inventory` (bool), `quantity_on_hand` (read-only: it changes only through stock movements), `low_stock_threshold` (alert level), and `initial_quantity` (**input only**, the opening count, required in the same request that turns `track_inventory` on, `400` without it; recorded as an `adjustment`). Sending a different `quantity_on_hand` is `400`. Routes: `POST/GET /api/items/<item_id>/options/<option_id>/stock-movements` (manual movements and one option's history) and `GET /api/items/low-stock` (tracked options at or below their threshold). Manual movement types: `restock` (in), `lost`, `damaged`, `expired`, `write_off`, `theft` (out, reason required), `adjustment` (either way, reason required); `sale` and `return` are written by orders only. A movement answer carries `quantity_on_hand` and `low_stock_alert_triggered` (true only when the move crosses from above the threshold to at or below it).

**Bulk.** `bulk-create` / `bulk-update` take one object or a list and answer with partial success (`created[]`/`updated[]` and `errors[]`); reorder by sending only `{item_id, sort_order}` pairs to `bulk-update`.

**Waitlist (feature `waitlist`).** For an item that is sold out (`is_available: false`, or, with `inventory` on, the named option tracks stock and has none left). `POST /api/items/<id>/waitlist` (storefront key, or staff MANAGER and above) takes `{email, quantity?, option_id?, name?}`: `201` the first time, `200` when the same email asks again for the same item and option (the quantity is updated, no second row); `409` while the item or option is in stock or the item already has 1,000 people waiting; the answer shows only the caller's own entry. `GET /api/items/<id>/waitlist?status=waiting|notified` (VIEWER and above) lists who is waiting, with their emails. `POST /api/items/<id>/restock-notify` (MANAGER and above; `{option_id?, dry_run?}`) emails each waiting customer whose item or option is in stock now, once, then marks the entry `notified`; the answer is `{notified, waiting, failed}` (`dry_run` adds `would_notify` and sends nothing). A send that fails (the tenant's daily email cap, no sender) leaves that entry `waiting` for the next run. All three are `403 FEATURE_DISABLED` while `waitlist` is off. There is no reservation: the first to order gets the stock.

Mounted at `/api/items` (`/api/v1/items` is the same route).

### GET `/api/items/<field>/<value>`

The one read route. `field` and `value` come from the URL, or are fixed by an alias; `/list` is the
alias with neither: every record, through the same filters, order and paging.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Same view also at:** `/api/items/category_id/<value>`, `/api/items/id/<value>`, `/api/items/list`, `/api/items/list/category/<value>`, `/api/items/sku/<value>`, `/api/items/status/<value>`
- **Operation id:** `items.find`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `name`, `sku` |
| `status` | exact-match filter on `status` |
| `category_id` | exact-match filter on `category_id` |
| `sort` | one of `sort_order`, `name`, `price`, `status`, `created_at` |
| `order` | `asc` (default) or `desc` |
| `front_visible` | `true` or `false`: only items shown (or hidden) on the storefront |
| `available` | `true` or `false`: only items that can (or cannot) be ordered now (`is_available`) |
| `exact` | `true`: an exact match on the looked-up value instead of a contains match (`1`, `true`, `yes`) |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `item_id` | any JSON |
| `name` | any JSON |
| `quantity` | any JSON |
| `price` | any JSON |
| `sku` | any JSON |
| `description` | any JSON |
| `short_description` | any JSON |
| `images` | any JSON |
| `category_id` | any JSON |
| `options` | any JSON |
| `sizes` | any JSON |
| `related_items` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `item_type` | any JSON |
| `combo_items` | any JSON |
| `is_taxable` | any JSON |
| `is_front_visible` | any JSON |
| `is_available` | any JSON |
| `sort_order` | any JSON |
| `customization_group_ids` | any JSON |
| `customization_groups` | any JSON |
| `extra_categories` | any JSON |
| `category_ids` | any JSON |
| `excluded_customization_group_ids` | any JSON |
| `is_active` | any JSON |

**Example** (`200`): `GET /api/items/id/{{item_id}}`

Answer:

```json
{
  "data": {
    "category_id": "categories_f71a37808c96",
    "category_ids": [
      "categories_f71a37808c96"
    ],
    "combo_items": [],
    "created_at": "2026-12-16T02:02:15.044797",
    "customization_group_ids": [],
    "customization_groups": [],
    "description": null,
    "excluded_customization_group_ids": [],
    "extra_categories": [],
    "images": [],
    "is_active": true,
    "is_available": true,
    "is_front_visible": true,
    "is_taxable": true,
    "item_id": "items_ae1fbb933d63",
    "item_type": "single",
    "name": "Postman Macaron Box",
    "options": [],
    "price": "24.00",
    "quantity": 10,
    "related_items": [],
    "short_description": "",
    "sizes": [],
    "sku": "PM-1797400935039",
    "sort_order": 0,
    "status": "active",
    "updated_at": "2026-12-16T02:02:15.047314"
  },
  "message": "Item retrieved"
}
```

**Example error** (`404`): `GET /api/items/id/items_missing`

Answer:

```json
{
  "data": null,
  "message": "Item not found"
}
```

### GET `/api/items/<item_id>/customization-groups`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `items.list_groups`

### POST `/api/items/<item_id>/customization-groups`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.create_group`

### PUT `/api/items/<item_id>/customization-groups`

Point the item at library groups (`action`: add, remove or set; default add): offered whatever the option.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.link_groups`

**Example** (`200`): `PUT /api/items/{{item_id}}/customization-groups`

Request body:

```json
{
  "action": "add",
  "group_ids": [
    "customizationgroups_b80fb488c568"
  ]
}
```

Answer:

```json
{
  "data": {
    "category_id": null,
    "category_ids": [],
    "combo_items": [],
    "created_at": "2026-12-16T02:02:25.724870",
    "customization_group_ids": [
      "customizationgroups_b80fb488c568"
    ],
    "customization_groups": [
      {
        "choices": [
          "{...}",
          "..."
        ],
        "customization_group_id": "customizationgroups_b80fb488c568",
        "from_category": false,
        "is_required": true,
        "library": true,
        "max_quantity_per_choice": null,
        "min_quantity_per_choice": 1,
        "name": "Postman Flavors 1797400945622",
        "option_ids": [],
        "sort_order": 0,
        "status": "active",
        "type": "slot_fill"
      }
    ],
    "description": null,
    "excluded_customization_group_ids": [],
    "extra_categories": [],
    "images": [],
    "is_active": true,
    "is_available": true,
    "is_front_visible": false,
    "is_taxable": true,
    "item_id": "items_5ce98314c827",
    "item_type": "single",
    "name": "Postman Box",
    "options": [
      {
        "bundle_available": true,
        "bundle_price": "0.00",
        "capacity": 6,
        "customization_group_ids": [],
        "low_stock_threshold": null,
        "name": "Box of 6",
        "option_id": "itemoptions_5d314bbf3f41",
        "price": "20.00",
        "price_range": "0",
        "quantity_on_hand": null,
        "sort_order": 0,
        "status": "active",
        "track_inventory": false
      }
    ],
    "price": "20.00",
    "quantity": 1,
    "related_items": [],
    "short_description": "",
    "sizes": [],
    "sku": "PML-1797400945720",
    "sort_order": 0,
    "status": "active",
    "updated_at": "2026-12-16T02:02:25.747982"
  },
  "message": "Customization groups updated"
}
```

**Example error** (`404`): `PUT /api/items/{{item_id}}/customization-groups`

Request body:

```json
{
  "group_ids": [
    "custgroups_missing"
  ]
}
```

Answer:

```json
{
  "data": null,
  "message": "Customization group not found: custgroups_missing"
}
```

### POST `/api/items/<item_id>/customization-groups/<group_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.update_group`

### PUT `/api/items/<item_id>/customization-groups/<group_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.update_group`

### DELETE `/api/items/<item_id>/customization-groups/<group_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.deactivate_group`

### POST `/api/items/<item_id>/customization-groups/<group_id>/choices`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.create_choices`

### POST `/api/items/<item_id>/customization-groups/<group_id>/choices/<choice_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.update_choice`

### PUT `/api/items/<item_id>/customization-groups/<group_id>/choices/<choice_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.update_choice`

### DELETE `/api/items/<item_id>/customization-groups/<group_id>/choices/<choice_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.deactivate_choice`

### POST `/api/items/<item_id>/customization-groups/<group_id>/choices/bulk-update`

One write for any number of choices; an entry that fails is reported in `errors[]`, the rest still go through.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.bulk_update_choices`

### PUT `/api/items/<item_id>/customization-groups/<group_id>/choices/bulk-update`

One write for any number of choices; an entry that fails is reported in `errors[]`, the rest still go through.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.bulk_update_choices`

### PUT `/api/items/<item_id>/excluded-customization-groups`

Opt this item out of groups its categories offer (`action`: add, remove or set; default add).

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.exclude_groups`

**Example** (`200`): `PUT /api/items/{{item_id}}/excluded-customization-groups`

Request body:

```json
{
  "action": "add",
  "group_ids": [
    "customizationgroups_b80fb488c568"
  ]
}
```

Answer:

```json
{
  "data": {
    "category_id": "categories_91500ada91db",
    "category_ids": [
      "categories_91500ada91db"
    ],
    "combo_items": [],
    "created_at": "2026-12-16T02:02:25.724870",
    "customization_group_ids": [],
    "customization_groups": [
      {
        "choices": [
          "{...}",
          "..."
        ],
        "customization_group_id": "customizationgroups_b80fb488c568",
        "from_category": false,
        "is_required": true,
        "library": true,
        "max_quantity_per_choice": null,
        "min_quantity_per_choice": 1,
        "name": "Postman Flavors 1797400945622",
        "option_ids": [
          "itemoptions_5d314bbf3f41"
        ],
        "sort_order": 0,
        "status": "active",
        "type": "slot_fill"
      }
    ],
    "description": null,
    "excluded_customization_group_ids": [
      "customizationgroups_b80fb488c568"
    ],
    "extra_categories": [],
    "images": [],
    "is_active": true,
    "is_available": true,
    "is_front_visible": false,
    "is_taxable": true,
    "item_id": "items_5ce98314c827",
    "item_type": "single",
    "name": "Postman Box",
    "options": [
      {
        "bundle_available": true,
        "bundle_price": "0.00",
        "capacity": 6,
        "customization_group_ids": [
          "customizationgroups_b80fb488c568"
        ],
        "low_stock_threshold": null,
        "name": "Box of 6",
        "option_id": "itemoptions_5d314bbf3f41",
        "price": "20.00",
        "price_range": "0",
        "quantity_on_hand": null,
        "sort_order": 0,
        "status": "active",
        "track_inventory": false
      }
    ],
    "price": "20.00",
    "quantity": 1,
    "related_items": [],
    "short_description": "",
    "sizes": [],
    "sku": "PML-1797400945720",
    "sort_order": null,
    "status": "active",
    "updated_at": "2026-12-16T02:02:25.891931"
  },
  "message": "Excluded customization groups updated"
}
```

### PUT `/api/items/<item_id>/options/<option_id>/customization-groups`

Point one option at library groups: offered only when that option is selected.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.link_option_groups`

**Example** (`200`): `PUT /api/items/{{item_id}}/options/{{option_id}}/customization-groups`

Request body:

```json
{
  "action": "set",
  "group_ids": [
    "customizationgroups_b80fb488c568"
  ]
}
```

Answer:

```json
{
  "data": {
    "category_id": null,
    "category_ids": [],
    "combo_items": [],
    "created_at": "2026-12-16T02:02:25.724870",
    "customization_group_ids": [
      "customizationgroups_b80fb488c568"
    ],
    "customization_groups": [
      {
        "choices": [
          "{...}",
          "..."
        ],
        "customization_group_id": "customizationgroups_b80fb488c568",
        "from_category": false,
        "is_required": true,
        "library": true,
        "max_quantity_per_choice": null,
        "min_quantity_per_choice": 1,
        "name": "Postman Flavors 1797400945622",
        "option_ids": [],
        "sort_order": 0,
        "status": "active",
        "type": "slot_fill"
      }
    ],
    "description": null,
    "excluded_customization_group_ids": [],
    "extra_categories": [],
    "images": [],
    "is_active": true,
    "is_available": true,
    "is_front_visible": false,
    "is_taxable": true,
    "item_id": "items_5ce98314c827",
    "item_type": "single",
    "name": "Postman Box",
    "options": [
      {
        "bundle_available": true,
        "bundle_price": "0.00",
        "capacity": 6,
        "customization_group_ids": [
          "customizationgroups_b80fb488c568"
        ],
        "low_stock_threshold": null,
        "name": "Box of 6",
        "option_id": "itemoptions_5d314bbf3f41",
        "price": "20.00",
        "price_range": "0",
        "quantity_on_hand": null,
        "sort_order": 0,
        "status": "active",
        "track_inventory": false
      }
    ],
    "price": "20.00",
    "quantity": 1,
    "related_items": [],
    "short_description": "",
    "sizes": [],
    "sku": "PML-1797400945720",
    "sort_order": 0,
    "status": "active",
    "updated_at": "2026-12-16T02:02:25.769343"
  },
  "message": "Customization groups updated"
}
```

### GET `/api/items/<item_id>/options/<option_id>/stock-movements`

One option's history, newest first (the item view's Stock History table).

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `items.list_stock_movements`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `name`, `sku` |
| `status` | exact-match filter on `status` |
| `category_id` | exact-match filter on `category_id` |
| `sort` | one of `sort_order`, `name`, `price`, `status`, `created_at` |
| `order` | `asc` (default) or `desc` |
| `front_visible` | `true` or `false`: only items shown (or hidden) on the storefront |
| `available` | `true` or `false`: only items that can (or cannot) be ordered now (`is_available`) |

**Example** (`200`): `GET /api/items/{{item_id}}/options/{{option_id}}/stock-movements`

Answer:

```json
{
  "data": [
    {
      "count_id": null,
      "created_at": "2026-12-16T02:02:28.086771",
      "delta": 2,
      "item_id": "items_e64dfa3cb129",
      "movement_id": "stockmovements_8da1fdf4c043",
      "movement_type": "return",
      "option_id": "itemoptions_2d077531de57",
      "order_id": "orders_f827756a9018",
      "reason": null,
      "resulting_balance": 13,
      "tenant_id": "a",
      "updated_at": "2026-12-16T02:02:28.086771",
      "user_id": null
    },
    "..."
  ],
  "message": "Stock movements retrieved",
  "pagination": {
    "cursor": null,
    "has_more": false,
    "limit": 5,
    "next_cursor": null
  }
}
```

### POST `/api/items/<item_id>/options/<option_id>/stock-movements`

Record a manual movement (restock, lost, damaged, expired, adjustment); returns the row, the new count and whether it crossed the low-stock level.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.create_stock_movement`

**Body (`StockMovementBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `movement_type` | string (enum) | yes |  | one of `restock`, `lost`, `damaged`, `expired`, `write_off`, `theft`, `adjustment` |
| `delta` | integer | yes |  | digits as text also accepted |
| `reason` | string | no |  | max 500 chars; null allowed |

**Example** (`201`): `POST /api/items/{{item_id}}/options/{{option_id}}/stock-movements`

Request body:

```json
{
  "delta": 5,
  "movement_type": "restock"
}
```

Answer:

```json
{
  "data": {
    "low_stock_alert_triggered": false,
    "movement": {
      "count_id": null,
      "created_at": "2026-12-16T02:02:27.787933",
      "delta": 5,
      "item_id": "items_e64dfa3cb129",
      "movement_id": "stockmovements_ba1f57cc0f6d",
      "movement_type": "restock",
      "option_id": "itemoptions_2d077531de57",
      "order_id": null,
      "reason": null,
      "resulting_balance": 15,
      "tenant_id": "a",
      "updated_at": "2026-12-16T02:02:27.787933",
      "user_id": "api-key"
    },
    "quantity_on_hand": 15
  },
  "message": "Stock movement recorded"
}
```

**Example error** (`400`): `POST /api/items/{{item_id}}/options/{{option_id}}/stock-movements`

Request body:

```json
{
  "delta": -1,
  "movement_type": "lost"
}
```

Answer:

```json
{
  "data": null,
  "message": "a reason is required for lost"
}
```

### POST `/api/items/<item_id>/restock-notify`

Email the waiting customers whose item or option is in stock now (once each). `dry_run` only counts them.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.restock_notify`

### GET `/api/items/<item_id>/waitlist`

Who is waiting for the item (staff). `?status=waiting|notified`.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `items.list_waitlist`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `status` | exact-match filter on `status` |

### POST `/api/items/<item_id>/waitlist`

A customer (storefront key) or staff for them joins a sold-out item's waitlist; joining twice updates the quantity (200, else 201).

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER); storefront key.
- **Operation id:** `items.join_waitlist`

### POST `/api/items/bulk-create`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.bulk_create`

**Body: one object, or a list of objects, each:**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | yes |  | max 200 chars; not blank |
| `quantity` | integer | no |  | min 0; digits as text also accepted |
| `price` | decimal (number or string) | no |  | min 0 |
| `sku` | string | no |  | max 80 chars |
| `description` | string | no |  | max 5000 chars; null allowed |
| `short_description` | string | no |  | max 1000 chars; null allowed |
| `images` | any JSON[] | no |  |  |
| `category_id` | string | no |  | max 64 chars; null allowed |
| `options` | any JSON[] | no |  |  |
| `sizes` | any JSON[] | no |  |  |
| `related_items` | string[] | no |  | duplicates dropped |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `archived`, `deleted` |
| `item_type` | string (enum) | no |  | one of `single`, `combo`, `trio` |
| `combo_items` | any JSON[] | no |  |  |
| `is_taxable` | FlexBool | no |  |  |
| `is_front_visible` | FlexBool | no |  |  |
| `is_available` | FlexBool | no |  |  |
| `sort_order` | integer | no |  | min 0; digits as text also accepted; null allowed; needs feature `sort_order` (ignored when off) |
| `customization_groups` | any JSON[] | no |  |  |
| `category_ids` | string[] | no |  | max 50 entries; duplicates dropped |

### POST `/api/items/bulk-update`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.bulk_update`

**Body: one object, or a list of objects, each (carries the key; optional `if_match`):**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 200 chars; not blank |
| `quantity` | integer | no |  | min 0; digits as text also accepted |
| `price` | decimal (number or string) | no |  | min 0 |
| `sku` | string | no |  | max 80 chars |
| `description` | string | no |  | max 5000 chars; null allowed |
| `short_description` | string | no |  | max 1000 chars; null allowed |
| `images` | any JSON[] | no |  |  |
| `category_id` | string | no |  | max 64 chars; null allowed |
| `options` | any JSON[] | no |  |  |
| `sizes` | any JSON[] | no |  |  |
| `related_items` | string[] | no |  | duplicates dropped |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `archived`, `deleted` |
| `item_type` | string (enum) | no |  | one of `single`, `combo`, `trio` |
| `combo_items` | any JSON[] | no |  |  |
| `is_taxable` | FlexBool | no |  |  |
| `is_front_visible` | FlexBool | no |  |  |
| `is_available` | FlexBool | no |  |  |
| `sort_order` | integer | no |  | min 0; digits as text also accepted; null allowed; needs feature `sort_order` (refused when off) |
| `customization_groups` | any JSON[] | no |  |  |
| `category_ids` | string[] | no |  | max 50 entries; duplicates dropped |
| `item_id` | string | no |  |  |

### PUT `/api/items/bulk-update`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.bulk_update`

**Body: one object, or a list of objects, each (carries the key; optional `if_match`):**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 200 chars; not blank |
| `quantity` | integer | no |  | min 0; digits as text also accepted |
| `price` | decimal (number or string) | no |  | min 0 |
| `sku` | string | no |  | max 80 chars |
| `description` | string | no |  | max 5000 chars; null allowed |
| `short_description` | string | no |  | max 1000 chars; null allowed |
| `images` | any JSON[] | no |  |  |
| `category_id` | string | no |  | max 64 chars; null allowed |
| `options` | any JSON[] | no |  |  |
| `sizes` | any JSON[] | no |  |  |
| `related_items` | string[] | no |  | duplicates dropped |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `archived`, `deleted` |
| `item_type` | string (enum) | no |  | one of `single`, `combo`, `trio` |
| `combo_items` | any JSON[] | no |  |  |
| `is_taxable` | FlexBool | no |  |  |
| `is_front_visible` | FlexBool | no |  |  |
| `is_available` | FlexBool | no |  |  |
| `sort_order` | integer | no |  | min 0; digits as text also accepted; null allowed; needs feature `sort_order` (refused when off) |
| `customization_groups` | any JSON[] | no |  |  |
| `category_ids` | string[] | no |  | max 50 entries; duplicates dropped |
| `item_id` | string | no |  |  |

### POST `/api/items/create`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.create`

**Body**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | yes |  | max 200 chars; not blank |
| `quantity` | integer | no |  | min 0; digits as text also accepted |
| `price` | decimal (number or string) | no |  | min 0 |
| `sku` | string | no |  | max 80 chars |
| `description` | string | no |  | max 5000 chars; null allowed |
| `short_description` | string | no |  | max 1000 chars; null allowed |
| `images` | any JSON[] | no |  |  |
| `category_id` | string | no |  | max 64 chars; null allowed |
| `options` | any JSON[] | no |  |  |
| `sizes` | any JSON[] | no |  |  |
| `related_items` | string[] | no |  | duplicates dropped |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `archived`, `deleted` |
| `item_type` | string (enum) | no |  | one of `single`, `combo`, `trio` |
| `combo_items` | any JSON[] | no |  |  |
| `is_taxable` | FlexBool | no |  |  |
| `is_front_visible` | FlexBool | no |  |  |
| `is_available` | FlexBool | no |  |  |
| `sort_order` | integer | no |  | min 0; digits as text also accepted; null allowed; needs feature `sort_order` (ignored when off) |
| `customization_groups` | any JSON[] | no |  |  |
| `category_ids` | string[] | no |  | max 50 entries; duplicates dropped |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `item_id` | any JSON |
| `name` | any JSON |
| `quantity` | any JSON |
| `price` | any JSON |
| `sku` | any JSON |
| `description` | any JSON |
| `short_description` | any JSON |
| `images` | any JSON |
| `category_id` | any JSON |
| `options` | any JSON |
| `sizes` | any JSON |
| `related_items` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `item_type` | any JSON |
| `combo_items` | any JSON |
| `is_taxable` | any JSON |
| `is_front_visible` | any JSON |
| `is_available` | any JSON |
| `sort_order` | any JSON |
| `customization_group_ids` | any JSON |
| `customization_groups` | any JSON |
| `extra_categories` | any JSON |
| `category_ids` | any JSON |
| `excluded_customization_group_ids` | any JSON |
| `is_active` | any JSON |

**Example** (`201`): `POST /api/items/create`

Request body:

```json
{
  "category_id": "categories_f71a37808c96",
  "is_front_visible": true,
  "is_taxable": true,
  "name": "Postman Macaron Box",
  "price": "24.00",
  "quantity": 10,
  "sku": "PM-1797400935039",
  "status": "active"
}
```

Answer:

```json
{
  "data": {
    "category_id": "categories_f71a37808c96",
    "category_ids": [
      "categories_f71a37808c96"
    ],
    "combo_items": [],
    "created_at": "2026-12-16T02:02:15.044797",
    "customization_group_ids": [],
    "customization_groups": [],
    "description": null,
    "excluded_customization_group_ids": [],
    "extra_categories": [],
    "images": [],
    "is_active": true,
    "is_available": true,
    "is_front_visible": true,
    "is_taxable": true,
    "item_id": "items_ae1fbb933d63",
    "item_type": "single",
    "name": "Postman Macaron Box",
    "options": [],
    "price": "24.00",
    "quantity": 10,
    "related_items": [],
    "short_description": "",
    "sizes": [],
    "sku": "PM-1797400935039",
    "sort_order": 0,
    "status": "active",
    "updated_at": "2026-12-16T02:02:15.047314"
  },
  "message": "Item created successfully"
}
```

**Example error** (`400`): `POST /api/items/create`

Request body:

```json
{
  "price": "1.00"
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "REQUIRED",
        "field": "name",
        "message": "is required"
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### POST `/api/items/create-item-image`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.create_image`

### POST `/api/items/create-item-option`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.create_option`

### POST `/api/items/create-item-size`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.create_size`

### POST `/api/items/deactivate/<item_id>/image/<image_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.deactivate_image`

### PUT `/api/items/deactivate/<item_id>/image/<image_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.deactivate_image`

### POST `/api/items/deactivate/<item_id>/option/<option_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.deactivate_option`

### PUT `/api/items/deactivate/<item_id>/option/<option_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.deactivate_option`

### POST `/api/items/deactivate/<item_id>/size/<size_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.deactivate_size`

### PUT `/api/items/deactivate/<item_id>/size/<size_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.deactivate_size`

### DELETE `/api/items/delete/<item_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.delete`

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `item_id` | any JSON |
| `name` | any JSON |
| `quantity` | any JSON |
| `price` | any JSON |
| `sku` | any JSON |
| `description` | any JSON |
| `short_description` | any JSON |
| `images` | any JSON |
| `category_id` | any JSON |
| `options` | any JSON |
| `sizes` | any JSON |
| `related_items` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `item_type` | any JSON |
| `combo_items` | any JSON |
| `is_taxable` | any JSON |
| `is_front_visible` | any JSON |
| `is_available` | any JSON |
| `sort_order` | any JSON |
| `customization_group_ids` | any JSON |
| `customization_groups` | any JSON |
| `extra_categories` | any JSON |
| `category_ids` | any JSON |
| `excluded_customization_group_ids` | any JSON |
| `is_active` | any JSON |

**Example** (`200`): `DELETE /api/items/delete/{{item_id}}`

Answer:

```json
{
  "data": {
    "category_id": "categories_f71a37808c96",
    "category_ids": [
      "categories_f71a37808c96"
    ],
    "combo_items": [],
    "created_at": "2026-12-16T02:02:15.044797",
    "customization_group_ids": [],
    "customization_groups": [],
    "description": "Twelve flavours",
    "excluded_customization_group_ids": [],
    "extra_categories": [],
    "images": [],
    "is_active": false,
    "is_available": true,
    "is_front_visible": true,
    "is_taxable": true,
    "item_id": "items_ae1fbb933d63",
    "item_type": "single",
    "name": "Postman Macaron Box",
    "options": [],
    "price": "26.00",
    "quantity": 10,
    "related_items": [],
    "short_description": "",
    "sizes": [],
    "sku": "PM-1797400935039",
    "sort_order": 0,
    "status": "deleted",
    "updated_at": "2026-12-16T02:02:15.487838"
  },
  "message": "Item deleted successfully"
}
```

### GET `/api/items/list/<item_id>/associate/available`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `items.associated_available`

### GET `/api/items/list/available`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `items.list_available`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `name`, `sku` |
| `status` | exact-match filter on `status` |
| `category_id` | exact-match filter on `category_id` |
| `sort` | one of `sort_order`, `name`, `price`, `status`, `created_at` |
| `order` | `asc` (default) or `desc` |
| `front_visible` | `true` or `false`: only items shown (or hidden) on the storefront |
| `available` | `true` or `false`: only items that can (or cannot) be ordered now (`is_available`) |

### GET `/api/items/low-stock`

Every tracked option with a threshold whose count is at or below it (the dashboard card and the items-list badge).

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `items.low_stock`

**Example** (`200`): `GET /api/items/low-stock`

Answer:

```json
{
  "data": [],
  "message": "Low-stock options retrieved"
}
```

### GET `/api/items/search`

Items whose name, SKU or description contains `?q=`.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `items.search`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `name`, `sku` |
| `status` | exact-match filter on `status` |
| `category_id` | exact-match filter on `category_id` |
| `sort` | one of `sort_order`, `name`, `price`, `status`, `created_at` |
| `order` | `asc` (default) or `desc` |
| `front_visible` | `true` or `false`: only items shown (or hidden) on the storefront |
| `available` | `true` or `false`: only items that can (or cannot) be ordered now (`is_available`) |

**Example** (`200`): `GET /api/items/search`

Answer:

```json
{
  "data": [
    {
      "category_id": "categories_f71a37808c96",
      "category_ids": [
        "categories_f71a37808c96"
      ],
      "combo_items": [],
      "created_at": "2026-12-16T02:02:15.044797",
      "customization_group_ids": [],
      "customization_groups": [],
      "description": null,
      "excluded_customization_group_ids": [],
      "extra_categories": [],
      "images": [],
      "is_active": true,
      "is_available": true,
      "is_front_visible": true,
      "is_taxable": true,
      "item_id": "items_ae1fbb933d63",
      "item_type": "single",
      "name": "Postman Macaron Box",
      "options": [],
      "price": "24.00",
      "quantity": 10,
      "related_items": [],
      "short_description": "",
      "sizes": [],
      "sku": "PM-1797400935039",
      "sort_order": 0,
      "status": "active",
      "updated_at": "2026-12-16T02:02:15.047314"
    }
  ],
  "message": "Items retrieved",
  "pagination": {
    "cursor": null,
    "has_more": false,
    "limit": 20,
    "next_cursor": null
  }
}
```

### POST `/api/items/update-associated-item/<item_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.update_associated`

**Body (`Associated`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `associated_item_ids` | string[] | yes |  | duplicates dropped |
| `action` | string (enum) | no |  | one of `add`, `remove` |

### PUT `/api/items/update-associated-item/<item_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.update_associated`

**Body (`Associated`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `associated_item_ids` | string[] | yes |  | duplicates dropped |
| `action` | string (enum) | no |  | one of `add`, `remove` |

### POST `/api/items/update-item-image/<item_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.update_image`

### PUT `/api/items/update-item-image/<item_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.update_image`

### POST `/api/items/update-item-option/<item_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.update_option`

### PUT `/api/items/update-item-option/<item_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.update_option`

### POST `/api/items/update-item-size/<item_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.update_size`

### PUT `/api/items/update-item-size/<item_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.update_size`

### POST `/api/items/update/<item_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.update`

**Body (partial: send only what changes)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 200 chars; not blank |
| `quantity` | integer | no |  | min 0; digits as text also accepted |
| `price` | decimal (number or string) | no |  | min 0 |
| `sku` | string | no |  | max 80 chars |
| `description` | string | no |  | max 5000 chars; null allowed |
| `short_description` | string | no |  | max 1000 chars; null allowed |
| `images` | any JSON[] | no |  |  |
| `category_id` | string | no |  | max 64 chars; null allowed |
| `options` | any JSON[] | no |  |  |
| `sizes` | any JSON[] | no |  |  |
| `related_items` | string[] | no |  | duplicates dropped |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `archived`, `deleted` |
| `item_type` | string (enum) | no |  | one of `single`, `combo`, `trio` |
| `combo_items` | any JSON[] | no |  |  |
| `is_taxable` | FlexBool | no |  |  |
| `is_front_visible` | FlexBool | no |  |  |
| `is_available` | FlexBool | no |  |  |
| `sort_order` | integer | no |  | min 0; digits as text also accepted; null allowed; needs feature `sort_order` (ignored when off) |
| `customization_groups` | any JSON[] | no |  |  |
| `category_ids` | string[] | no |  | max 50 entries; duplicates dropped |
| `item_id` | string | no |  |  |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `item_id` | any JSON |
| `name` | any JSON |
| `quantity` | any JSON |
| `price` | any JSON |
| `sku` | any JSON |
| `description` | any JSON |
| `short_description` | any JSON |
| `images` | any JSON |
| `category_id` | any JSON |
| `options` | any JSON |
| `sizes` | any JSON |
| `related_items` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `item_type` | any JSON |
| `combo_items` | any JSON |
| `is_taxable` | any JSON |
| `is_front_visible` | any JSON |
| `is_available` | any JSON |
| `sort_order` | any JSON |
| `customization_group_ids` | any JSON |
| `customization_groups` | any JSON |
| `extra_categories` | any JSON |
| `category_ids` | any JSON |
| `excluded_customization_group_ids` | any JSON |
| `is_active` | any JSON |

**Example** (`200`): `POST /api/items/update/{{item_id}}`

Request body:

```json
{
  "description": "Twelve flavours"
}
```

Answer:

```json
{
  "data": {
    "category_id": "categories_f71a37808c96",
    "category_ids": [
      "categories_f71a37808c96"
    ],
    "combo_items": [],
    "created_at": "2026-12-16T02:02:15.044797",
    "customization_group_ids": [],
    "customization_groups": [],
    "description": "Twelve flavours",
    "excluded_customization_group_ids": [],
    "extra_categories": [],
    "images": [],
    "is_active": true,
    "is_available": true,
    "is_front_visible": true,
    "is_taxable": true,
    "item_id": "items_ae1fbb933d63",
    "item_type": "single",
    "name": "Postman Macaron Box",
    "options": [],
    "price": "26.00",
    "quantity": 10,
    "related_items": [],
    "short_description": "",
    "sizes": [],
    "sku": "PM-1797400935039",
    "sort_order": 0,
    "status": "active",
    "updated_at": "2026-12-16T02:02:15.288371"
  },
  "message": "Item updated successfully"
}
```

### PUT `/api/items/update/<item_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.update`

**Body (partial: send only what changes)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 200 chars; not blank |
| `quantity` | integer | no |  | min 0; digits as text also accepted |
| `price` | decimal (number or string) | no |  | min 0 |
| `sku` | string | no |  | max 80 chars |
| `description` | string | no |  | max 5000 chars; null allowed |
| `short_description` | string | no |  | max 1000 chars; null allowed |
| `images` | any JSON[] | no |  |  |
| `category_id` | string | no |  | max 64 chars; null allowed |
| `options` | any JSON[] | no |  |  |
| `sizes` | any JSON[] | no |  |  |
| `related_items` | string[] | no |  | duplicates dropped |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `archived`, `deleted` |
| `item_type` | string (enum) | no |  | one of `single`, `combo`, `trio` |
| `combo_items` | any JSON[] | no |  |  |
| `is_taxable` | FlexBool | no |  |  |
| `is_front_visible` | FlexBool | no |  |  |
| `is_available` | FlexBool | no |  |  |
| `sort_order` | integer | no |  | min 0; digits as text also accepted; null allowed; needs feature `sort_order` (ignored when off) |
| `customization_groups` | any JSON[] | no |  |  |
| `category_ids` | string[] | no |  | max 50 entries; duplicates dropped |
| `item_id` | string | no |  |  |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `item_id` | any JSON |
| `name` | any JSON |
| `quantity` | any JSON |
| `price` | any JSON |
| `sku` | any JSON |
| `description` | any JSON |
| `short_description` | any JSON |
| `images` | any JSON |
| `category_id` | any JSON |
| `options` | any JSON |
| `sizes` | any JSON |
| `related_items` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `item_type` | any JSON |
| `combo_items` | any JSON |
| `is_taxable` | any JSON |
| `is_front_visible` | any JSON |
| `is_available` | any JSON |
| `sort_order` | any JSON |
| `customization_group_ids` | any JSON |
| `customization_groups` | any JSON |
| `extra_categories` | any JSON |
| `category_ids` | any JSON |
| `excluded_customization_group_ids` | any JSON |
| `is_active` | any JSON |

**Example** (`200`): `PUT /api/items/update/{{item_id}}`

Request body:

```json
{
  "price": "26.00"
}
```

Answer:

```json
{
  "data": {
    "category_id": "categories_f71a37808c96",
    "category_ids": [
      "categories_f71a37808c96"
    ],
    "combo_items": [],
    "created_at": "2026-12-16T02:02:15.044797",
    "customization_group_ids": [],
    "customization_groups": [],
    "description": null,
    "excluded_customization_group_ids": [],
    "extra_categories": [],
    "images": [],
    "is_active": true,
    "is_available": true,
    "is_front_visible": true,
    "is_taxable": true,
    "item_id": "items_ae1fbb933d63",
    "item_type": "single",
    "name": "Postman Macaron Box",
    "options": [],
    "price": "26.00",
    "quantity": 10,
    "related_items": [],
    "short_description": "",
    "sizes": [],
    "sku": "PM-1797400935039",
    "sort_order": 0,
    "status": "active",
    "updated_at": "2026-12-16T02:02:15.264767"
  },
  "message": "Item updated successfully"
}
```

**Example error** (`400`): `PUT /api/items/update/{{item_id}}`

Request body:

```json
{
  "oops": 1
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "UNKNOWN_FIELD",
        "field": "oops",
        "message": "is not a field of this resource"
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### POST `/api/items/update/<item_id>/<status>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.set_status`

### PUT `/api/items/update/<item_id>/<status>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.set_status`

### POST `/api/items/update/category`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.move_category`

**Body (`MoveItems`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `item_ids` | string[] | yes |  | max 500 entries; duplicates dropped |
| `category_id` | string | no |  | max 64 chars; not blank |
| `category_ids` | string[] | no |  | max 50 entries; duplicates dropped |
| `action` | string (enum) | no |  | one of `add`, `remove`, `set` |

### PUT `/api/items/update/category`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `items.move_category`

**Body (`MoveItems`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `item_ids` | string[] | yes |  | max 500 entries; duplicates dropped |
| `category_id` | string | no |  | max 64 chars; not blank |
| `category_ids` | string[] | no |  | max 50 entries; duplicates dropped |
| `action` | string (enum) | no |  | one of `add`, `remove`, `set` |

**Example** (`200`): `PUT /api/items/update/category`

Request body:

```json
{
  "action": "add",
  "category_ids": [
    "categories_da5a216bd10e"
  ],
  "item_ids": [
    "items_ae1fbb933d63"
  ]
}
```

Answer:

```json
{
  "data": {
    "category_id": null,
    "category_ids": [
      "categories_da5a216bd10e"
    ],
    "item": [
      {
        "categories": [
          "{...}",
          "..."
        ],
        "category_id": "categories_f71a37808c96",
        "category_ids": [
          "categories_f71a37808c96",
          "..."
        ],
        "combo_items": [],
        "created_at": "2026-12-16T02:02:15.044797",
        "customization_group_ids": [],
        "description": "Twelve flavours",
        "excluded_customization_group_ids": [],
        "extra_categories": [
          "{...}"
        ],
        "images": [],
        "is_active": true,
        "is_available": true,
        "is_front_visible": true,
        "is_taxable": true,
        "item_id": "items_ae1fbb933d63",
        "item_type": "single",
        "name": "Postman Macaron Box",
        "options": [],
        "price": "26.00",
        "quantity": 10,
        "related_items": [],
        "short_description": "",
        "sizes": [],
        "sku": "PM-1797400935039",
        "sort_order": 0,
        "status": "active",
        "tenant_id": "a",
        "updated_at": "2026-12-16T02:02:15.366198"
      }
    ]
  },
  "message": "Items updated successfully"
}
```

**Example error** (`400`): `PUT /api/items/update/category`

Request body:

```json
{
  "action": "remove",
  "category_ids": [
    "categories_f71a37808c96"
  ],
  "item_ids": [
    "items_ae1fbb933d63"
  ]
}
```

Answer:

```json
{
  "data": null,
  "message": "Item items_ae1fbb933d63 would be left in no category"
}
```


## Categories

`GET /api/categories/list` always sorts ascending by `sort_order` (feature `sort_order`, on by default), ties and missing values by name; `sort_order` defaults to one past the highest existing value on create, so a new category never jumps to the front. Reorder with `PUT /api/categories/bulk-update` sending only `{category_id, sort_order}` pairs. With the feature off a body that carries `sort_order` is `403 FEATURE_DISABLED` on bulk reorder and ignored on create. `DELETE .../delete/<id>` is soft, `.../purge/<id>` is hard.

Mounted at `/api/categories` (`/api/v1/categories` is the same route).

### PUT `/api/categories/<category_id>/customization-groups`

Offer library groups on every item of this category (`action`: add, remove or set; default add). An item can opt out.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `categories.link_groups`

**Example** (`200`): `PUT /api/categories/{{category_id}}/customization-groups`

Request body:

```json
{
  "action": "add",
  "group_ids": [
    "customizationgroups_b80fb488c568"
  ]
}
```

Answer:

```json
{
  "data": {
    "category_id": "categories_91500ada91db",
    "created_at": "2026-12-16T02:02:25.820871",
    "customization_group_ids": [
      "customizationgroups_b80fb488c568"
    ],
    "description": null,
    "is_active": false,
    "name": "Postman Group Cat 1797400945815",
    "sort_order": 3,
    "status": "inactive",
    "updated_at": "2026-12-16T02:02:25.864633"
  },
  "message": "Customization groups updated"
}
```

**Example error** (`404`): `PUT /api/categories/{{category_id}}/customization-groups`

Request body:

```json
{
  "group_ids": [
    "custgroups_missing"
  ]
}
```

Answer:

```json
{
  "data": null,
  "message": "Customization group not found: custgroups_missing"
}
```

### GET `/api/categories/<field>/<value>`

The one read route. `field` and `value` come from the URL, or are fixed by an alias; `/list` is the
alias with neither: every record, through the same filters, order and paging.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Same view also at:** `/api/categories/id/<value>`, `/api/categories/list`, `/api/categories/list/status/<value>`, `/api/categories/name/<value>`, `/api/categories/status/<value>`
- **Operation id:** `categories.find`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `name`, `description` |
| `status` | exact-match filter on `status` |
| `sort` | one of `sort_order`, `name`, `status` |
| `order` | `asc` (default) or `desc` |
| `exact` | `true`: an exact match on the looked-up value instead of a contains match (`1`, `true`, `yes`) |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `category_id` | any JSON |
| `name` | any JSON |
| `description` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `sort_order` | any JSON |
| `customization_group_ids` | any JSON |
| `is_active` | any JSON |

### POST `/api/categories/bulk-create`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `categories.bulk_create`

**Body: one object, or a list of objects, each:**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | yes |  | max 120 chars; not blank |
| `description` | string | no |  | max 2000 chars |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `archived`, `deleted` |
| `sort_order` | integer | no |  | min 0; digits as text also accepted; needs feature `sort_order` (ignored when off) |

### DELETE `/api/categories/bulk-delete`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `categories.bulk_delete`

### POST `/api/categories/bulk-update`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `categories.bulk_update`

**Body: one object, or a list of objects, each (carries the key; optional `if_match`):**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 120 chars; not blank |
| `description` | string | no |  | max 2000 chars |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `archived`, `deleted` |
| `sort_order` | integer | no |  | min 0; digits as text also accepted; needs feature `sort_order` (refused when off) |
| `category_id` | string | no |  |  |

### PUT `/api/categories/bulk-update`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `categories.bulk_update`

**Body: one object, or a list of objects, each (carries the key; optional `if_match`):**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 120 chars; not blank |
| `description` | string | no |  | max 2000 chars |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `archived`, `deleted` |
| `sort_order` | integer | no |  | min 0; digits as text also accepted; needs feature `sort_order` (refused when off) |
| `category_id` | string | no |  |  |

### POST `/api/categories/bulk-upsert`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `categories.bulk_upsert`

**Body: a list; entries with the key update, entries without create:**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | yes |  | max 120 chars; not blank |
| `description` | string | no |  | max 2000 chars |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `archived`, `deleted` |
| `sort_order` | integer | no |  | min 0; digits as text also accepted; needs feature `sort_order` (ignored when off) |

### PUT `/api/categories/bulk-upsert`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `categories.bulk_upsert`

**Body: a list; entries with the key update, entries without create:**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | yes |  | max 120 chars; not blank |
| `description` | string | no |  | max 2000 chars |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `archived`, `deleted` |
| `sort_order` | integer | no |  | min 0; digits as text also accepted; needs feature `sort_order` (ignored when off) |

### POST `/api/categories/create`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `categories.create`

**Body**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | yes |  | max 120 chars; not blank |
| `description` | string | no |  | max 2000 chars |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `archived`, `deleted` |
| `sort_order` | integer | no |  | min 0; digits as text also accepted; needs feature `sort_order` (ignored when off) |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `category_id` | any JSON |
| `name` | any JSON |
| `description` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `sort_order` | any JSON |
| `customization_group_ids` | any JSON |
| `is_active` | any JSON |

**Example** (`201`): `POST /api/categories/create`

Request body:

```json
{
  "name": "Postman Boxes 1797400935015"
}
```

Answer:

```json
{
  "data": {
    "category_id": "categories_f71a37808c96",
    "created_at": "2026-12-16T02:02:15.020347",
    "customization_group_ids": [],
    "description": null,
    "is_active": false,
    "name": "Postman Boxes 1797400935015",
    "sort_order": 0,
    "status": "inactive",
    "updated_at": "2026-12-16T02:02:15.023021"
  },
  "message": "Category created successfully"
}
```

**Example error** (`403`): `POST /api/categories/create`

Request body:

```json
{
  "name": "Must not be created"
}
```

Answer:

```json
{
  "data": null,
  "error_code": "TENANT_READ_ONLY",
  "message": "Forbidden"
}
```

### DELETE `/api/categories/delete/<category_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `categories.delete`

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `category_id` | any JSON |
| `name` | any JSON |
| `description` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `sort_order` | any JSON |
| `customization_group_ids` | any JSON |
| `is_active` | any JSON |

### GET `/api/categories/list/category/<category_id>`

The items of a category: the item handler's `/list/category/<id>` (a category name works too).

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `categories.items`

### DELETE `/api/categories/purge/<category_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `categories.purge`

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `category_id` | any JSON |
| `name` | any JSON |
| `description` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `sort_order` | any JSON |
| `customization_group_ids` | any JSON |
| `is_active` | any JSON |

### POST `/api/categories/update/<category_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `categories.update`

**Body (partial: send only what changes)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 120 chars; not blank |
| `description` | string | no |  | max 2000 chars |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `archived`, `deleted` |
| `sort_order` | integer | no |  | min 0; digits as text also accepted; needs feature `sort_order` (ignored when off) |
| `category_id` | string | no |  |  |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `category_id` | any JSON |
| `name` | any JSON |
| `description` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `sort_order` | any JSON |
| `customization_group_ids` | any JSON |
| `is_active` | any JSON |

### PUT `/api/categories/update/<category_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `categories.update`

**Body (partial: send only what changes)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 120 chars; not blank |
| `description` | string | no |  | max 2000 chars |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `archived`, `deleted` |
| `sort_order` | integer | no |  | min 0; digits as text also accepted; needs feature `sort_order` (ignored when off) |
| `category_id` | string | no |  |  |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `category_id` | any JSON |
| `name` | any JSON |
| `description` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `sort_order` | any JSON |
| `customization_group_ids` | any JSON |
| `is_active` | any JSON |

### POST `/api/categories/update/<category_id>/status/<status>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `categories.set_status`

### PUT `/api/categories/update/<category_id>/status/<status>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `categories.set_status`


## Customization groups (library)

Mounted at `/api/customization-groups` (`/api/v1/customization-groups` is the same route).

### GET `/api/customization-groups/<field>/<value>`

The one read route. `field` and `value` come from the URL, or are fixed by an alias; `/list` is the
alias with neither: every record, through the same filters, order and paging.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Same view also at:** `/api/customization-groups/id/<value>`, `/api/customization-groups/list`, `/api/customization-groups/status/<value>`
- **Operation id:** `customization groups.find`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `name`, `description` |
| `status` | exact-match filter on `status` |
| `sort` | one of `sort_order`, `name`, `status` |
| `order` | `asc` (default) or `desc` |
| `exact` | `true`: an exact match on the looked-up value instead of a contains match (`1`, `true`, `yes`) |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `customization_group_id` | any JSON |
| `name` | any JSON |
| `description` | any JSON |
| `type` | any JSON |
| `is_required` | any JSON |
| `min_quantity_per_choice` | any JSON |
| `max_quantity_per_choice` | any JSON |
| `sort_order` | any JSON |
| `status` | any JSON |
| `choices` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `is_active` | any JSON |

**Example** (`200`): `GET /api/customization-groups/id/{{group_id}}`

Answer:

```json
{
  "data": {
    "choices": [
      {
        "choice_id": "custchoices_0b890c642c3e",
        "name": "Madagascar Vanilla",
        "price_modifier": "0.00",
        "sort_order": 0,
        "status": "active"
      },
      "..."
    ],
    "created_at": "2026-12-16T02:02:25.626795",
    "customization_group_id": "customizationgroups_b80fb488c568",
    "description": null,
    "is_active": true,
    "is_required": true,
    "max_quantity_per_choice": null,
    "min_quantity_per_choice": 1,
    "name": "Postman Flavors 1797400945622",
    "sort_order": 0,
    "status": "active",
    "type": "slot_fill",
    "updated_at": "2026-12-16T02:02:25.627040"
  },
  "message": "Customization group retrieved"
}
```

**Example error** (`404`): `GET /api/customization-groups/id/custgroups_missing`

Answer:

```json
{
  "data": null,
  "message": "Customization group not found"
}
```

### POST `/api/customization-groups/create`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `customization groups.create`

**Body**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | yes |  | max 200 chars; not blank |
| `description` | string | no |  | max 2000 chars; null allowed |
| `type` | string (enum) | no |  | one of `slot_fill`, `multi_select` |
| `is_required` | boolean | no |  |  |
| `min_quantity_per_choice` | integer | no |  | min 1; digits as text also accepted |
| `max_quantity_per_choice` | integer | no |  | min 1; digits as text also accepted; null allowed |
| `sort_order` | integer | no |  | min 0; digits as text also accepted |
| `status` | string (enum) | no |  | one of `active`, `inactive` |
| `choices` | object[] | no |  |  |
| `choices[].choice_id` | string | no |  | max 64 chars; null allowed |
| `choices[].name` | string | yes |  | max 200 chars; not blank |
| `choices[].price_modifier` | decimal (number or string) | no |  | null allowed |
| `choices[].sort_order` | integer | no |  | min 0; digits as text also accepted |
| `choices[].status` | string (enum) | no |  | one of `active`, `inactive` |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `customization_group_id` | any JSON |
| `name` | any JSON |
| `description` | any JSON |
| `type` | any JSON |
| `is_required` | any JSON |
| `min_quantity_per_choice` | any JSON |
| `max_quantity_per_choice` | any JSON |
| `sort_order` | any JSON |
| `status` | any JSON |
| `choices` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `is_active` | any JSON |

**Example** (`201`): `POST /api/customization-groups/create`

Request body:

```json
{
  "choices": [
    {
      "name": "Madagascar Vanilla"
    },
    "..."
  ],
  "is_required": true,
  "name": "Postman Flavors 1797400945622",
  "type": "slot_fill"
}
```

Answer:

```json
{
  "data": {
    "choices": [
      {
        "choice_id": "custchoices_0b890c642c3e",
        "name": "Madagascar Vanilla",
        "price_modifier": "0.00",
        "sort_order": 0,
        "status": "active"
      },
      "..."
    ],
    "created_at": "2026-12-16T02:02:25.626795",
    "customization_group_id": "customizationgroups_b80fb488c568",
    "description": null,
    "is_active": true,
    "is_required": true,
    "max_quantity_per_choice": null,
    "min_quantity_per_choice": 1,
    "name": "Postman Flavors 1797400945622",
    "sort_order": 0,
    "status": "active",
    "type": "slot_fill",
    "updated_at": "2026-12-16T02:02:25.627040"
  },
  "message": "Customization group created successfully"
}
```

**Example error** (`400`): `POST /api/customization-groups/create`

Request body:

```json
{
  "type": "slot_fill"
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "REQUIRED",
        "field": "name",
        "message": "is required"
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### DELETE `/api/customization-groups/delete/<customization_group_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `customization groups.delete`

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `customization_group_id` | any JSON |
| `name` | any JSON |
| `description` | any JSON |
| `type` | any JSON |
| `is_required` | any JSON |
| `min_quantity_per_choice` | any JSON |
| `max_quantity_per_choice` | any JSON |
| `sort_order` | any JSON |
| `status` | any JSON |
| `choices` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `is_active` | any JSON |

**Example** (`200`): `DELETE /api/customization-groups/delete/{{copy_id}}`

Answer:

```json
{
  "data": {
    "choices": [
      {
        "choice_id": "custchoices_12bd9ee25d82",
        "name": "Madagascar Vanilla",
        "price_modifier": "0.00",
        "sort_order": 0,
        "status": "active"
      },
      "..."
    ],
    "created_at": "2026-12-16T02:02:25.967136",
    "customization_group_id": "customizationgroups_289c1bf83800",
    "description": "Updated by Postman",
    "is_active": false,
    "is_required": true,
    "max_quantity_per_choice": null,
    "min_quantity_per_choice": 1,
    "name": "Postman Flavors 1797400945622 (copy)",
    "sort_order": 0,
    "status": "inactive",
    "type": "slot_fill",
    "updated_at": "2026-12-16T02:02:25.996551"
  },
  "message": "Customization group deleted successfully"
}
```

### POST `/api/customization-groups/duplicate/<group_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `customization_groups.duplicate`

**Example** (`201`): `POST /api/customization-groups/duplicate/{{group_id}}`

Answer:

```json
{
  "data": {
    "choices": [
      {
        "choice_id": "custchoices_12bd9ee25d82",
        "name": "Madagascar Vanilla",
        "price_modifier": "0.00",
        "sort_order": 0,
        "status": "active"
      },
      "..."
    ],
    "created_at": "2026-12-16T02:02:25.967136",
    "customization_group_id": "customizationgroups_289c1bf83800",
    "description": "Updated by Postman",
    "is_active": true,
    "is_required": true,
    "max_quantity_per_choice": null,
    "min_quantity_per_choice": 1,
    "name": "Postman Flavors 1797400945622 (copy)",
    "sort_order": 0,
    "status": "active",
    "type": "slot_fill",
    "updated_at": "2026-12-16T02:02:25.967362"
  },
  "message": "Customization group duplicated"
}
```

**Example error** (`404`): `POST /api/customization-groups/duplicate/custgroups_missing`

Answer:

```json
{
  "data": null,
  "message": "Customization group not found"
}
```

### POST `/api/customization-groups/update/<customization_group_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `customization groups.update`

**Body (partial: send only what changes)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 200 chars; not blank |
| `description` | string | no |  | max 2000 chars; null allowed |
| `type` | string (enum) | no |  | one of `slot_fill`, `multi_select` |
| `is_required` | boolean | no |  |  |
| `min_quantity_per_choice` | integer | no |  | min 1; digits as text also accepted |
| `max_quantity_per_choice` | integer | no |  | min 1; digits as text also accepted; null allowed |
| `sort_order` | integer | no |  | min 0; digits as text also accepted |
| `status` | string (enum) | no |  | one of `active`, `inactive` |
| `choices` | object[] | no |  |  |
| `choices[].choice_id` | string | no |  | max 64 chars; null allowed |
| `choices[].name` | string | yes |  | max 200 chars; not blank |
| `choices[].price_modifier` | decimal (number or string) | no |  | null allowed |
| `choices[].sort_order` | integer | no |  | min 0; digits as text also accepted |
| `choices[].status` | string (enum) | no |  | one of `active`, `inactive` |
| `customization_group_id` | string | no |  |  |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `customization_group_id` | any JSON |
| `name` | any JSON |
| `description` | any JSON |
| `type` | any JSON |
| `is_required` | any JSON |
| `min_quantity_per_choice` | any JSON |
| `max_quantity_per_choice` | any JSON |
| `sort_order` | any JSON |
| `status` | any JSON |
| `choices` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `is_active` | any JSON |

### PUT `/api/customization-groups/update/<customization_group_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `customization groups.update`

**Body (partial: send only what changes)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 200 chars; not blank |
| `description` | string | no |  | max 2000 chars; null allowed |
| `type` | string (enum) | no |  | one of `slot_fill`, `multi_select` |
| `is_required` | boolean | no |  |  |
| `min_quantity_per_choice` | integer | no |  | min 1; digits as text also accepted |
| `max_quantity_per_choice` | integer | no |  | min 1; digits as text also accepted; null allowed |
| `sort_order` | integer | no |  | min 0; digits as text also accepted |
| `status` | string (enum) | no |  | one of `active`, `inactive` |
| `choices` | object[] | no |  |  |
| `choices[].choice_id` | string | no |  | max 64 chars; null allowed |
| `choices[].name` | string | yes |  | max 200 chars; not blank |
| `choices[].price_modifier` | decimal (number or string) | no |  | null allowed |
| `choices[].sort_order` | integer | no |  | min 0; digits as text also accepted |
| `choices[].status` | string (enum) | no |  | one of `active`, `inactive` |
| `customization_group_id` | string | no |  |  |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `customization_group_id` | any JSON |
| `name` | any JSON |
| `description` | any JSON |
| `type` | any JSON |
| `is_required` | any JSON |
| `min_quantity_per_choice` | any JSON |
| `max_quantity_per_choice` | any JSON |
| `sort_order` | any JSON |
| `status` | any JSON |
| `choices` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `is_active` | any JSON |

**Example** (`200`): `PUT /api/customization-groups/update/{{group_id}}`

Request body:

```json
{
  "choices": [
    {
      "name": "Pistachio"
    }
  ],
  "description": "Updated by Postman"
}
```

Answer:

```json
{
  "data": {
    "choices": [
      {
        "choice_id": "custchoices_0b890c642c3e",
        "name": "Madagascar Vanilla",
        "price_modifier": "0.00",
        "sort_order": 0,
        "status": "active"
      },
      "..."
    ],
    "created_at": "2026-12-16T02:02:25.626795",
    "customization_group_id": "customizationgroups_b80fb488c568",
    "description": "Updated by Postman",
    "is_active": true,
    "is_required": true,
    "max_quantity_per_choice": null,
    "min_quantity_per_choice": 1,
    "name": "Postman Flavors 1797400945622",
    "sort_order": 0,
    "status": "active",
    "type": "slot_fill",
    "updated_at": "2026-12-16T02:02:25.694988"
  },
  "message": "Customization group updated successfully"
}
```

**Example error** (`400`): `PUT /api/customization-groups/update/{{group_id}}`

Request body:

```json
{
  "oops": 1
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "UNKNOWN_FIELD",
        "field": "oops",
        "message": "is not a field of this resource"
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### GET `/api/customization-groups/usage/<group_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `customization_groups.usage`

**Example** (`200`): `GET /api/customization-groups/usage/{{group_id}}`

Answer:

```json
{
  "data": {
    "categories": [
      {
        "category_id": "categories_91500ada91db",
        "name": "Postman Group Cat 1797400945815",
        "status": "inactive"
      }
    ],
    "customization_group_id": "customizationgroups_b80fb488c568",
    "orphaned": false,
    "used_by": [
      {
        "all_options": true,
        "item_id": "items_5ce98314c827",
        "name": "Postman Box",
        "option_ids": [
          "itemoptions_5d314bbf3f41"
        ],
        "status": "active",
        "via_category": true
      }
    ]
  },
  "message": "Customization group usage retrieved"
}
```


## Discounts

A discount has a `scope`: `order` (reduces every catalogue line, prorated), `item`, `category` or `associated_items` (only the lines whose item, category or listed items match), and a `type`: `percent` (`discount_value` is a percentage, at most 100) or `fixed` (a flat amount). The largest reduction wins per line; tip and delivery lines are never discounted; a scope that matches nothing is a silent no-op (the id is stored, no line is reduced). A discount is usable when its `status` is `active` and now is within `start_datetime` to `end_datetime`. `GET /api/discounts/lookup?code=<code>` resolves a promo code (exact, case-sensitive) to the discount: `404` unknown, `410` inactive or expired; an order or preorder then carries the id in `discount_ids`.

Mounted at `/api/discounts` (`/api/v1/discounts` is the same route).

### GET `/api/discounts/<field>/<value>`

The one read route. `field` and `value` come from the URL, or are fixed by an alias; `/list` is the
alias with neither: every record, through the same filters, order and paging.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Same view also at:** `/api/discounts/code/<value>`, `/api/discounts/id/<value>`, `/api/discounts/list`, `/api/discounts/lookup`, `/api/discounts/search`, `/api/discounts/status/<value>`
- **Operation id:** `discounts.find`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `code`, `name` |
| `status` | exact-match filter on `status` |
| `type` | exact-match filter on `type` |
| `scope` | `read`, `pay` or `full` (default `read`) |
| `code` | exact-match filter on `code` |
| `name` | exact-match filter on `name` |
| `sort` | one of `name`, `start_datetime`, `end_datetime`, `status` |
| `order` | `asc` (default) or `desc` |
| `exact` | `true`: an exact match on the looked-up value instead of a contains match (`1`, `true`, `yes`) |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `name` | any JSON |
| `start_datetime` | any JSON |
| `end_datetime` | any JSON |
| `min_quantity` | any JSON |
| `discount_id` | any JSON |
| `discount_value` | any JSON |
| `type` | any JSON |
| `scope` | any JSON |
| `item_id` | any JSON |
| `associated_item_ids` | any JSON |
| `category_id` | any JSON |
| `description` | any JSON |
| `code` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `discountApplyType` | any JSON |
| `is_active` | any JSON |

**Example** (`200`): `GET /api/discounts/id/{{discount_id}}`

Answer:

```json
{
  "data": {
    "associated_item_ids": [],
    "category_id": null,
    "code": "0D2840",
    "created_at": "2026-12-16T02:02:03.602331",
    "description": "created from Postman",
    "discountApplyType": "pre_tax",
    "discount_id": "discounts_0713f209e085",
    "discount_value": "12.5",
    "end_datetime": "2027-02-14T02:02:00",
    "is_active": false,
    "item_id": null,
    "min_quantity": 0,
    "name": "Postman 1797400923594",
    "scope": "order",
    "start_datetime": "2026-12-15T02:02:00",
    "status": "inactive",
    "type": "percent",
    "updated_at": "2026-12-16T02:02:03.606389"
  },
  "message": "Discount retrieved"
}
```

**Example error** (`404`): `GET /api/discounts/id/discounts_missing`

Answer:

```json
{
  "data": null,
  "message": "Discount not found"
}
```

### POST `/api/discounts/update/<discount_id>/status/<status>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Same view also at:** `/api/discounts/activate/<discount_id>`, `/api/discounts/deactivate/<discount_id>`
- **Operation id:** `discounts.set_status`

**Example** (`200`): `POST /api/discounts/update/{{discount_id}}/status/active`

Answer:

```json
{
  "data": {
    "associated_item_ids": [],
    "category_id": null,
    "code": "0D2840",
    "created_at": "2026-12-16T02:02:03.602331",
    "description": "updated via POST",
    "discountApplyType": "pre_tax",
    "discount_id": "discounts_0713f209e085",
    "discount_value": "15.5",
    "end_datetime": "2027-02-14T02:02:00",
    "is_active": true,
    "item_id": null,
    "min_quantity": 2,
    "name": "Postman renamed",
    "scope": "order",
    "start_datetime": "2026-12-15T02:02:00",
    "status": "active",
    "type": "percent",
    "updated_at": "2026-12-16T02:02:04.132471"
  },
  "message": "Discount status updated successfully"
}
```

### PUT `/api/discounts/update/<discount_id>/status/<status>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Same view also at:** `/api/discounts/activate/<discount_id>`, `/api/discounts/deactivate/<discount_id>`
- **Operation id:** `discounts.set_status`

**Example** (`200`): `PUT /api/discounts/update/{{discount_id}}/status/suspended`

Answer:

```json
{
  "data": {
    "associated_item_ids": [],
    "category_id": null,
    "code": "0D2840",
    "created_at": "2026-12-16T02:02:03.602331",
    "description": "updated via POST",
    "discountApplyType": "pre_tax",
    "discount_id": "discounts_0713f209e085",
    "discount_value": "15.5",
    "end_datetime": "2027-02-14T02:02:00",
    "is_active": false,
    "item_id": null,
    "min_quantity": 2,
    "name": "Postman renamed",
    "scope": "order",
    "start_datetime": "2026-12-15T02:02:00",
    "status": "suspended",
    "type": "percent",
    "updated_at": "2026-12-16T02:02:04.111264"
  },
  "message": "Discount status updated successfully"
}
```

**Example error** (`400`): `PUT /api/discounts/update/{{discount_id}}/status/banana`

Answer:

```json
{
  "data": null,
  "message": "Invalid status: one of active, inactive, suspended, canceled"
}
```

### POST `/api/discounts/bulk-create`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `discounts.bulk_create`

**Body: one object, or a list of objects, each:**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | yes |  | max 120 chars; not blank |
| `start_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | yes |  |  |
| `end_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | yes |  |  |
| `min_quantity` | integer | no |  | min 0; digits as text also accepted |
| `discount_value` | decimal (number or string) | yes |  | min 0 |
| `type` | string (enum) | no |  | one of `percent`, `price`, `fixed` |
| `scope` | string (enum) | yes |  | one of `order`, `item`, `category`, `associated_items` |
| `item_id` | string | no |  | max 64 chars |
| `associated_item_ids` | string[] | no |  | max 200 entries; duplicates dropped |
| `category_id` | string | no |  | max 64 chars |
| `description` | string | yes |  | max 2000 chars; not blank |
| `code` | string | no |  | max 64 chars; not blank |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `canceled`, `expired`, `deleted` |
| `discountApplyType` | string (enum) | no |  | one of `pre_tax`, `post_tax`, `none` |

**Example** (`201`): `POST /api/discounts/bulk-create`

Request body:

```json
[
  {
    "description": "a",
    "discount_value": 2,
    "end_datetime": "2027-02-14T02:02",
    "name": "PM bulk A 1797400924203",
    "scope": "order",
    "start_datetime": "2026-12-15T02:02",
    "type": "fixed"
  },
  "..."
]
```

Answer:

```json
{
  "data": {
    "created": [
      {
        "associated_item_ids": [],
        "category_id": null,
        "code": "D9630D",
        "created_at": "2026-12-16T02:02:04.208795",
        "description": "a",
        "discountApplyType": "pre_tax",
        "discount_id": "discounts_db81512448c2",
        "discount_value": "2",
        "end_datetime": "2027-02-14T02:02:00",
        "is_active": false,
        "item_id": null,
        "min_quantity": 0,
        "name": "PM bulk A 1797400924203",
        "scope": "order",
        "start_datetime": "2026-12-15T02:02:00",
        "status": "inactive",
        "type": "fixed",
        "updated_at": "2026-12-16T02:02:04.212638"
      },
      "..."
    ],
    "errors": [
      {
        "entry": "{...}",
        "errors": [
          "{...}",
          "..."
        ]
      }
    ],
    "etags": {
      "discounts_8a55f1c6cf03": "\"2026-12-16T02:02:04.225693\"",
      "discounts_db81512448c2": "\"2026-12-16T02:02:04.212638\""
    }
  },
  "message": "2 discounts created successfully"
}
```

### DELETE `/api/discounts/bulk-delete`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `discounts.bulk_delete`

**Example** (`200`): `DELETE /api/discounts/bulk-delete`

Request body:

```json
{
  "ids": [
    "discounts_db81512448c2"
  ]
}
```

Answer:

```json
{
  "data": {
    "deleted": [
      {
        "associated_item_ids": [],
        "category_id": null,
        "code": "D9630D",
        "created_at": "2026-12-16T02:02:04.208795",
        "description": "bulk updated via POST",
        "discountApplyType": "pre_tax",
        "discount_id": "discounts_db81512448c2",
        "discount_value": "2",
        "end_datetime": "2027-02-14T02:02:00",
        "is_active": false,
        "item_id": null,
        "min_quantity": 0,
        "name": "PM bulk A 1797400924203",
        "scope": "order",
        "start_datetime": "2026-12-15T02:02:00",
        "status": "deleted",
        "type": "fixed",
        "updated_at": "2026-12-16T02:02:04.312785"
      }
    ],
    "errors": []
  },
  "message": "1 deleted successfully"
}
```

### POST `/api/discounts/bulk-update`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `discounts.bulk_update`

**Body: one object, or a list of objects, each (carries the key; optional `if_match`):**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 120 chars; not blank |
| `start_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | no |  |  |
| `end_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | no |  |  |
| `min_quantity` | integer | no |  | min 0; digits as text also accepted |
| `discount_value` | decimal (number or string) | no |  | min 0 |
| `type` | string (enum) | no |  | one of `percent`, `price`, `fixed` |
| `scope` | string (enum) | no |  | one of `order`, `item`, `category`, `associated_items` |
| `item_id` | string | no |  | max 64 chars |
| `associated_item_ids` | string[] | no |  | max 200 entries; duplicates dropped |
| `category_id` | string | no |  | max 64 chars |
| `description` | string | no |  | max 2000 chars; not blank |
| `code` | string | no |  | max 64 chars; not blank |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `canceled`, `expired`, `deleted` |
| `discountApplyType` | string (enum) | no |  | one of `pre_tax`, `post_tax`, `none` |
| `discount_id` | string | no |  |  |

**Example** (`200`): `POST /api/discounts/bulk-update`

Request body:

```json
[
  {
    "description": "bulk updated via POST",
    "discount_id": "discounts_db81512448c2"
  }
]
```

Answer:

```json
{
  "data": {
    "errors": [],
    "etags": {
      "discounts_db81512448c2": "\"2026-12-16T02:02:04.287353\""
    },
    "updated": [
      {
        "associated_item_ids": [],
        "category_id": null,
        "code": "D9630D",
        "created_at": "2026-12-16T02:02:04.208795",
        "description": "bulk updated via POST",
        "discountApplyType": "pre_tax",
        "discount_id": "discounts_db81512448c2",
        "discount_value": "2",
        "end_datetime": "2027-02-14T02:02:00",
        "is_active": false,
        "item_id": null,
        "min_quantity": 0,
        "name": "PM bulk A 1797400924203",
        "scope": "order",
        "start_datetime": "2026-12-15T02:02:00",
        "status": "inactive",
        "type": "fixed",
        "updated_at": "2026-12-16T02:02:04.287353"
      }
    ]
  },
  "message": "1 discounts updated successfully"
}
```

### PUT `/api/discounts/bulk-update`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `discounts.bulk_update`

**Body: one object, or a list of objects, each (carries the key; optional `if_match`):**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 120 chars; not blank |
| `start_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | no |  |  |
| `end_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | no |  |  |
| `min_quantity` | integer | no |  | min 0; digits as text also accepted |
| `discount_value` | decimal (number or string) | no |  | min 0 |
| `type` | string (enum) | no |  | one of `percent`, `price`, `fixed` |
| `scope` | string (enum) | no |  | one of `order`, `item`, `category`, `associated_items` |
| `item_id` | string | no |  | max 64 chars |
| `associated_item_ids` | string[] | no |  | max 200 entries; duplicates dropped |
| `category_id` | string | no |  | max 64 chars |
| `description` | string | no |  | max 2000 chars; not blank |
| `code` | string | no |  | max 64 chars; not blank |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `canceled`, `expired`, `deleted` |
| `discountApplyType` | string (enum) | no |  | one of `pre_tax`, `post_tax`, `none` |
| `discount_id` | string | no |  |  |

**Example** (`200`): `PUT /api/discounts/bulk-update`

Request body:

```json
[
  {
    "description": "bulk updated",
    "discount_id": "discounts_db81512448c2"
  }
]
```

Answer:

```json
{
  "data": {
    "errors": [],
    "etags": {
      "discounts_db81512448c2": "\"2026-12-16T02:02:04.256506\""
    },
    "updated": [
      {
        "associated_item_ids": [],
        "category_id": null,
        "code": "D9630D",
        "created_at": "2026-12-16T02:02:04.208795",
        "description": "bulk updated",
        "discountApplyType": "pre_tax",
        "discount_id": "discounts_db81512448c2",
        "discount_value": "2",
        "end_datetime": "2027-02-14T02:02:00",
        "is_active": false,
        "item_id": null,
        "min_quantity": 0,
        "name": "PM bulk A 1797400924203",
        "scope": "order",
        "start_datetime": "2026-12-15T02:02:00",
        "status": "inactive",
        "type": "fixed",
        "updated_at": "2026-12-16T02:02:04.256506"
      }
    ]
  },
  "message": "1 discounts updated successfully"
}
```

### POST `/api/discounts/bulk-upsert`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `discounts.bulk_upsert`

**Body: a list; entries with the key update, entries without create:**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | yes |  | max 120 chars; not blank |
| `start_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | yes |  |  |
| `end_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | yes |  |  |
| `min_quantity` | integer | no |  | min 0; digits as text also accepted |
| `discount_value` | decimal (number or string) | yes |  | min 0 |
| `type` | string (enum) | no |  | one of `percent`, `price`, `fixed` |
| `scope` | string (enum) | yes |  | one of `order`, `item`, `category`, `associated_items` |
| `item_id` | string | no |  | max 64 chars |
| `associated_item_ids` | string[] | no |  | max 200 entries; duplicates dropped |
| `category_id` | string | no |  | max 64 chars |
| `description` | string | yes |  | max 2000 chars; not blank |
| `code` | string | no |  | max 64 chars; not blank |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `canceled`, `expired`, `deleted` |
| `discountApplyType` | string (enum) | no |  | one of `pre_tax`, `post_tax`, `none` |

### PUT `/api/discounts/bulk-upsert`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `discounts.bulk_upsert`

**Body: a list; entries with the key update, entries without create:**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | yes |  | max 120 chars; not blank |
| `start_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | yes |  |  |
| `end_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | yes |  |  |
| `min_quantity` | integer | no |  | min 0; digits as text also accepted |
| `discount_value` | decimal (number or string) | yes |  | min 0 |
| `type` | string (enum) | no |  | one of `percent`, `price`, `fixed` |
| `scope` | string (enum) | yes |  | one of `order`, `item`, `category`, `associated_items` |
| `item_id` | string | no |  | max 64 chars |
| `associated_item_ids` | string[] | no |  | max 200 entries; duplicates dropped |
| `category_id` | string | no |  | max 64 chars |
| `description` | string | yes |  | max 2000 chars; not blank |
| `code` | string | no |  | max 64 chars; not blank |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `canceled`, `expired`, `deleted` |
| `discountApplyType` | string (enum) | no |  | one of `pre_tax`, `post_tax`, `none` |

**Example** (`200`): `PUT /api/discounts/bulk-upsert`

Request body:

```json
[
  {
    "code": "WELCOME10",
    "description": "10% off the whole order for new customers",
    "discount_value": 10,
    "end_datetime": "2027-02-14T02:02",
    "name": "Welcome 10% off",
    "scope": "order",
    "start_datetime": "2026-12-15T02:02",
    "status": "active",
    "type": "percent"
  },
  "..."
]
```

Answer:

```json
{
  "data": {
    "created": [
      {
        "associated_item_ids": [],
        "category_id": null,
        "code": "WELCOME10",
        "created_at": "2026-12-16T02:02:03.478143",
        "description": "10% off the whole order for new customers",
        "discountApplyType": "pre_tax",
        "discount_id": "discounts_cce55e9e580a",
        "discount_value": "10",
        "end_datetime": "2027-02-14T02:02:00",
        "is_active": true,
        "item_id": null,
        "min_quantity": 0,
        "name": "Welcome 10% off",
        "scope": "order",
        "start_datetime": "2026-12-15T02:02:00",
        "status": "active",
        "type": "percent",
        "updated_at": "2026-12-16T02:02:03.482133"
      },
      "..."
    ],
    "errors": [],
    "etags": {
      "discounts_82c94881c257": "\"2026-12-16T02:02:03.583240\"",
      "discounts_9adbba5c831d": "\"2026-12-16T02:02:03.563963\"",
      "discounts_cce55e9e580a": "\"2026-12-16T02:02:03.482133\"",
      "discounts_dff64333d16e": "\"2026-12-16T02:02:03.495592\""
    },
    "updated": []
  },
  "message": "4 created, 0 updated"
}
```

### POST `/api/discounts/create`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `discounts.create`

**Body**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | yes |  | max 120 chars; not blank |
| `start_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | yes |  |  |
| `end_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | yes |  |  |
| `min_quantity` | integer | no |  | min 0; digits as text also accepted |
| `discount_value` | decimal (number or string) | yes |  | min 0 |
| `type` | string (enum) | no |  | one of `percent`, `price`, `fixed` |
| `scope` | string (enum) | yes |  | one of `order`, `item`, `category`, `associated_items` |
| `item_id` | string | no |  | max 64 chars |
| `associated_item_ids` | string[] | no |  | max 200 entries; duplicates dropped |
| `category_id` | string | no |  | max 64 chars |
| `description` | string | yes |  | max 2000 chars; not blank |
| `code` | string | no |  | max 64 chars; not blank |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `canceled`, `expired`, `deleted` |
| `discountApplyType` | string (enum) | no |  | one of `pre_tax`, `post_tax`, `none` |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `name` | any JSON |
| `start_datetime` | any JSON |
| `end_datetime` | any JSON |
| `min_quantity` | any JSON |
| `discount_id` | any JSON |
| `discount_value` | any JSON |
| `type` | any JSON |
| `scope` | any JSON |
| `item_id` | any JSON |
| `associated_item_ids` | any JSON |
| `category_id` | any JSON |
| `description` | any JSON |
| `code` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `discountApplyType` | any JSON |
| `is_active` | any JSON |

**Example** (`201`): `POST /api/discounts/create`

Request body:

```json
{
  "description": "created from Postman",
  "discount_value": 12.5,
  "end_datetime": "2027-02-14T02:02",
  "name": "Postman 1797400923594",
  "scope": "order",
  "start_datetime": "2026-12-15T02:02",
  "type": "percent"
}
```

Answer:

```json
{
  "data": {
    "associated_item_ids": [],
    "category_id": null,
    "code": "0D2840",
    "created_at": "2026-12-16T02:02:03.602331",
    "description": "created from Postman",
    "discountApplyType": "pre_tax",
    "discount_id": "discounts_0713f209e085",
    "discount_value": "12.5",
    "end_datetime": "2027-02-14T02:02:00",
    "is_active": false,
    "item_id": null,
    "min_quantity": 0,
    "name": "Postman 1797400923594",
    "scope": "order",
    "start_datetime": "2026-12-15T02:02:00",
    "status": "inactive",
    "type": "percent",
    "updated_at": "2026-12-16T02:02:03.606389"
  },
  "message": "Discount created successfully"
}
```

**Example error** (`400`): `POST /api/discounts/create`

Request body:

```json
{
  "description": "x",
  "discount_value": 5,
  "end_datetime": "2027-02-14T02:02",
  "name": "x",
  "scope": "item",
  "start_datetime": "2026-12-15T02:02",
  "type": "percent"
}
```

Answer:

```json
{
  "data": null,
  "message": "item_id is required for a discount with scope 'item'"
}
```

### DELETE `/api/discounts/delete/<discount_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `discounts.delete`

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `name` | any JSON |
| `start_datetime` | any JSON |
| `end_datetime` | any JSON |
| `min_quantity` | any JSON |
| `discount_id` | any JSON |
| `discount_value` | any JSON |
| `type` | any JSON |
| `scope` | any JSON |
| `item_id` | any JSON |
| `associated_item_ids` | any JSON |
| `category_id` | any JSON |
| `description` | any JSON |
| `code` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `discountApplyType` | any JSON |
| `is_active` | any JSON |

**Example** (`200`): `DELETE /api/discounts/delete/{{discount_id}}`

Answer:

```json
{
  "data": {
    "associated_item_ids": [],
    "category_id": null,
    "code": "0D2840",
    "created_at": "2026-12-16T02:02:03.602331",
    "description": "updated via POST",
    "discountApplyType": "pre_tax",
    "discount_id": "discounts_0713f209e085",
    "discount_value": "15.5",
    "end_datetime": "2027-02-14T02:02:00",
    "is_active": false,
    "item_id": null,
    "min_quantity": 2,
    "name": "Postman renamed",
    "scope": "order",
    "start_datetime": "2026-12-15T02:02:00",
    "status": "deleted",
    "type": "percent",
    "updated_at": "2026-12-16T02:02:04.332791"
  },
  "message": "Discount deleted successfully"
}
```

### DELETE `/api/discounts/purge/<discount_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `discounts.purge`

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `name` | any JSON |
| `start_datetime` | any JSON |
| `end_datetime` | any JSON |
| `min_quantity` | any JSON |
| `discount_id` | any JSON |
| `discount_value` | any JSON |
| `type` | any JSON |
| `scope` | any JSON |
| `item_id` | any JSON |
| `associated_item_ids` | any JSON |
| `category_id` | any JSON |
| `description` | any JSON |
| `code` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `discountApplyType` | any JSON |
| `is_active` | any JSON |

**Example** (`200`): `DELETE /api/discounts/purge/{{discount_id}}`

Answer:

```json
{
  "data": {
    "associated_item_ids": [],
    "category_id": null,
    "code": "0D2840",
    "created_at": "2026-12-16T02:02:03.602331",
    "description": "updated via POST",
    "discountApplyType": "pre_tax",
    "discount_id": "discounts_0713f209e085",
    "discount_value": "15.5",
    "end_datetime": "2027-02-14T02:02:00",
    "is_active": false,
    "item_id": null,
    "min_quantity": 2,
    "name": "Postman renamed",
    "scope": "order",
    "start_datetime": "2026-12-15T02:02:00",
    "status": "deleted",
    "type": "percent",
    "updated_at": "2026-12-16T02:02:04.332791"
  },
  "message": "Discount purged"
}
```

### POST `/api/discounts/update/<discount_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `discounts.update`

**Body (partial: send only what changes)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 120 chars; not blank |
| `start_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | no |  |  |
| `end_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | no |  |  |
| `min_quantity` | integer | no |  | min 0; digits as text also accepted |
| `discount_value` | decimal (number or string) | no |  | min 0 |
| `type` | string (enum) | no |  | one of `percent`, `price`, `fixed` |
| `scope` | string (enum) | no |  | one of `order`, `item`, `category`, `associated_items` |
| `item_id` | string | no |  | max 64 chars |
| `associated_item_ids` | string[] | no |  | max 200 entries; duplicates dropped |
| `category_id` | string | no |  | max 64 chars |
| `description` | string | no |  | max 2000 chars; not blank |
| `code` | string | no |  | max 64 chars; not blank |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `canceled`, `expired`, `deleted` |
| `discountApplyType` | string (enum) | no |  | one of `pre_tax`, `post_tax`, `none` |
| `discount_id` | string | no |  |  |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `name` | any JSON |
| `start_datetime` | any JSON |
| `end_datetime` | any JSON |
| `min_quantity` | any JSON |
| `discount_id` | any JSON |
| `discount_value` | any JSON |
| `type` | any JSON |
| `scope` | any JSON |
| `item_id` | any JSON |
| `associated_item_ids` | any JSON |
| `category_id` | any JSON |
| `description` | any JSON |
| `code` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `discountApplyType` | any JSON |
| `is_active` | any JSON |

**Example** (`200`): `POST /api/discounts/update/{{discount_id}}`

Request body:

```json
{
  "description": "updated via POST"
}
```

Answer:

```json
{
  "data": {
    "associated_item_ids": [],
    "category_id": null,
    "code": "0D2840",
    "created_at": "2026-12-16T02:02:03.602331",
    "description": "updated via POST",
    "discountApplyType": "pre_tax",
    "discount_id": "discounts_0713f209e085",
    "discount_value": "15.5",
    "end_datetime": "2027-02-14T02:02:00",
    "is_active": false,
    "item_id": null,
    "min_quantity": 2,
    "name": "Postman 1797400923594",
    "scope": "order",
    "start_datetime": "2026-12-15T02:02:00",
    "status": "inactive",
    "type": "percent",
    "updated_at": "2026-12-16T02:02:04.030769"
  },
  "message": "Discount updated successfully"
}
```

### PUT `/api/discounts/update/<discount_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `discounts.update`

**Body (partial: send only what changes)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 120 chars; not blank |
| `start_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | no |  |  |
| `end_datetime` | datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset | no |  |  |
| `min_quantity` | integer | no |  | min 0; digits as text also accepted |
| `discount_value` | decimal (number or string) | no |  | min 0 |
| `type` | string (enum) | no |  | one of `percent`, `price`, `fixed` |
| `scope` | string (enum) | no |  | one of `order`, `item`, `category`, `associated_items` |
| `item_id` | string | no |  | max 64 chars |
| `associated_item_ids` | string[] | no |  | max 200 entries; duplicates dropped |
| `category_id` | string | no |  | max 64 chars |
| `description` | string | no |  | max 2000 chars; not blank |
| `code` | string | no |  | max 64 chars; not blank |
| `status` | string (enum) | no |  | one of `active`, `inactive`, `suspended`, `canceled`, `expired`, `deleted` |
| `discountApplyType` | string (enum) | no |  | one of `pre_tax`, `post_tax`, `none` |
| `discount_id` | string | no |  |  |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `name` | any JSON |
| `start_datetime` | any JSON |
| `end_datetime` | any JSON |
| `min_quantity` | any JSON |
| `discount_id` | any JSON |
| `discount_value` | any JSON |
| `type` | any JSON |
| `scope` | any JSON |
| `item_id` | any JSON |
| `associated_item_ids` | any JSON |
| `category_id` | any JSON |
| `description` | any JSON |
| `code` | any JSON |
| `status` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `discountApplyType` | any JSON |
| `is_active` | any JSON |

**Example** (`200`): `PUT /api/discounts/update/{{discount_id}}`

Request body:

```json
{
  "discount_value": 15.5,
  "min_quantity": 2
}
```

Answer:

```json
{
  "data": {
    "associated_item_ids": [],
    "category_id": null,
    "code": "0D2840",
    "created_at": "2026-12-16T02:02:03.602331",
    "description": "created from Postman",
    "discountApplyType": "pre_tax",
    "discount_id": "discounts_0713f209e085",
    "discount_value": "15.5",
    "end_datetime": "2027-02-14T02:02:00",
    "is_active": false,
    "item_id": null,
    "min_quantity": 2,
    "name": "Postman 1797400923594",
    "scope": "order",
    "start_datetime": "2026-12-15T02:02:00",
    "status": "inactive",
    "type": "percent",
    "updated_at": "2026-12-16T02:02:04.002394"
  },
  "message": "Discount updated successfully"
}
```

**Example error** (`412`): `PUT /api/discounts/update/{{discount_id}}`

Request body:

```json
{
  "name": "never saved"
}
```

Answer:

```json
{
  "data": {
    "current": {
      "associated_item_ids": [],
      "category_id": null,
      "code": "0D2840",
      "created_at": "2026-12-16T02:02:03.602331",
      "description": "updated via POST",
      "discountApplyType": "pre_tax",
      "discount_id": "discounts_0713f209e085",
      "discount_value": "15.5",
      "end_datetime": "2027-02-14T02:02:00",
      "is_active": false,
      "item_id": null,
      "min_quantity": 2,
      "name": "Postman renamed",
      "scope": "order",
      "start_datetime": "2026-12-15T02:02:00",
      "status": "inactive",
      "type": "percent",
      "updated_at": "2026-12-16T02:02:04.062073"
    },
    "current_etag": "\"2026-12-16T02:02:04.062073\""
  },
  "error_code": "VERSION_CONFLICT",
  "message": "This discount was changed by someone else: reload it and try again"
}
```


## Markets

A market is a pickup or sales location. Its address is geocoded once on create and again on update only when the address fields changed (civic number, street, town, postal code, province, country); a failed lookup leaves the market without coordinates. Orders keep the market coordinates from the time they were placed: changing a market does not move existing orders.


**Opening hours per weekday** (tenant feature `market_hours`, off by default: both routes, the storefront read too, are `403 FEATURE_DISABLED` otherwise)**.** `GET /api/markets/<id>/hours` (VIEWER and above; the storefront key too) returns `{market_id, name, timezone, weekly_hours, open_now}`; `PUT /api/markets/<id>/hours` (`POST` too; MANAGER and above, audited) replaces the whole list from `{weekly_hours: [{day, closed}| {day, open, close}]}` (`[]` clears it). `day` is 0 (Monday) to 6 (Sunday), listed at most once; times are 24-hour `HH:MM` in the tenant's time zone, `close` after `open` (a day that runs past midnight is two entries). A day with no entry has no hours and counts as closed for `open_now`. These are machine-readable and separate from the display sentence `hours` and from `operation_days`; `weekly_hours` is on the market record but cannot be set by create or update (`400`). Nothing in the API refuses an order outside these hours yet: orders carry no market.

Mounted at `/api/markets` (`/api/v1/markets` is the same route).

### GET `/api/markets/<field>/<value>`

The one read route. `field` and `value` come from the URL, or are fixed by an alias; `/list` is the
alias with neither: every record, through the same filters, order and paging.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Same view also at:** `/api/markets/id/<value>`, `/api/markets/list`, `/api/markets/status/<value>`
- **Operation id:** `markets.find`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `name` |
| `status` | exact-match filter on `status` |
| `market_type` | exact-match filter on `market_type` |
| `sort` | one of `name`, `start_date`, `end_date`, `status` |
| `order` | `asc` (default) or `desc` |
| `exact` | `true`: an exact match on the looked-up value instead of a contains match (`1`, `true`, `yes`) |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `market_id` | any JSON |
| `name` | any JSON |
| `status` | any JSON |
| `start_date` | any JSON |
| `end_date` | any JSON |
| `operation_days` | any JSON |
| `hours` | any JSON |
| `cutoff_day` | any JSON |
| `cutoff_hour` | any JSON |
| `location` | any JSON |
| `extra_dates` | any JSON |
| `excluded_dates` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `market_type` | any JSON |
| `notes` | any JSON |
| `messages` | any JSON |
| `weekly_hours` | any JSON |

**Example** (`200`): `GET /api/markets/id/{{market_id}}`

Answer:

```json
{
  "data": {
    "created_at": "2026-12-16T02:02:05.141285",
    "cutoff_day": 4,
    "cutoff_hour": 18,
    "end_date": "2027-06-14",
    "excluded_dates": [],
    "extra_dates": [
      {
        "date": "2026-12-26",
        "hours": "9am - 2pm",
        "label": "Extra Wednesday market"
      }
    ],
    "hours": "7:30am - 1:00pm",
    "location": {
      "address_id": "address_1ebccc011cdc",
      "civic_number": "665",
      "country": "Canada",
      "geocode_source": "payload",
      "latitude": "45.9636",
      "longitude": "-66.6431",
      "postal_code": "E3B 1K4",
      "province": "NB",
      "street_name": "George St",
      "town": "Fredericton"
    },
    "market_id": "markets_d44d5c73c224",
    "market_type": "seasonal",
    "messages": [
      {
        "body": "Show it at the stand.",
        "created_at": "2026-12-16T02:02:05.141369",
        "end_date": "2027-06-14",
        "is_active": true,
        "message_id": "none_cfcef950fe9c",
        "start_date": "2026-12-16",
        "target_dates": [],
        "title": "Bring your order number",
        "type": "info",
        "updated_at": "2026-12-16T02:02:05.141377"
      }
    ],
    "name": "Boyce Farmers Market (alpha example)",
    "notes": [
      "Pickup at the Sweet Vanilla stand, west entrance"
    ],
    "operation_days": [
      5
    ],
    "start_date": "2026-12-16",
    "status": "Active",
    "updated_at": "2026-12-16T02:02:05.141688"
  },
  "message": "Market retrieved"
}
```

**Example error** (`400`): `GET /api/markets/status/Banana`

Answer:

```json
{
  "data": null,
  "message": "Invalid status"
}
```

### GET `/api/markets/<market_id>/hours`

The market's opening hours per weekday and whether it is open right now (tenant time zone).

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER); storefront key.
- **Operation id:** `markets.hours`

### POST `/api/markets/<market_id>/hours`

Replace the market's weekly hours (`{weekly_hours: [{day, closed | open, close}]}`, `[]` clears them). Audited.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `markets.set_hours`

### PUT `/api/markets/<market_id>/hours`

Replace the market's weekly hours (`{weekly_hours: [{day, closed | open, close}]}`, `[]` clears them). Audited.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `markets.set_hours`

### GET `/api/markets/active`

Active markets with their pickup dates and live messages (not paginated).

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `markets.active`

**Example** (`200`): `GET /api/markets/active`

Answer:

```json
{
  "data": [
    {
      "available_dates": [
        "{...}",
        "..."
      ],
      "created_at": "2026-12-16T02:02:05.169559",
      "cutoff_day": null,
      "cutoff_hour": null,
      "end_date": "2027-06-14",
      "excluded_dates": [],
      "extra_dates": [],
      "hours": null,
      "location": {
        "address_id": "address_f19d190aa3b0",
        "civic_number": "5",
        "country": "Canada",
        "geocode_source": "payload",
        "latitude": "46.0984",
        "longitude": "-64.7131",
        "postal_code": "E1A 1A1",
        "province": "NB",
        "street_name": "Elm St",
        "town": "Dieppe"
      },
      "market_id": "markets_189cb77d7f65",
      "market_type": "seasonal",
      "messages": [],
      "name": "Postman market 1797400925163",
      "notes": [],
      "operation_days": [
        "5"
      ],
      "start_date": "2026-12-16",
      "status": "Active",
      "updated_at": "2026-12-16T02:02:05.169970"
    },
    "..."
  ],
  "message": "Active markets retrieved successfully"
}
```

**Example error** (`403`): `GET /api/markets/active`

Answer:

```json
{
  "data": null,
  "message": "Forbidden"
}
```

### GET `/api/markets/available-dates/<market_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `markets.available_dates`

**Example** (`200`): `GET /api/markets/available-dates/{{market_id}}`

Answer:

```json
{
  "data": {
    "dates": [
      {
        "date": "2026-12-19",
        "hours": "7:30am - 1:00pm",
        "label": "Boyce Farmers Market (alpha example)",
        "type": "regular"
      },
      "..."
    ],
    "location": {
      "address_id": "address_1ebccc011cdc",
      "civic_number": "665",
      "country": "Canada",
      "geocode_source": "payload",
      "latitude": "45.9636",
      "longitude": "-66.6431",
      "postal_code": "E3B 1K4",
      "province": "NB",
      "street_name": "George St",
      "town": "Fredericton"
    },
    "market_id": "markets_d44d5c73c224",
    "name": "Boyce Farmers Market (alpha example)"
  },
  "message": "Available market dates retrieved successfully"
}
```

**Example error** (`404`): `GET /api/markets/available-dates/{{market_id}}`

Answer:

```json
{
  "data": null,
  "message": "Market not found"
}
```

### POST `/api/markets/create`

One object, or an array (all-or-nothing: every entry is checked and built before any is saved).

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `markets.create`

**Body**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | yes |  | max 120 chars; not blank |
| `status` | string (enum) | no |  | one of `Active`, `Inactive`; case-insensitive |
| `start_date` | date `YYYY-MM-DD` | yes |  |  |
| `end_date` | date `YYYY-MM-DD` | yes |  |  |
| `operation_days` | integer[] | yes |  | max 7 entries |
| `hours` | string | no |  | max 100 chars; null allowed |
| `cutoff_day` | integer | no |  | min 0; max 6; digits as text also accepted; null allowed |
| `cutoff_hour` | integer | no |  | min 0; max 23; digits as text also accepted; null allowed |
| `location` | object | yes |  |  |
| `location.address_id` | string | no |  | max 64 chars; null allowed |
| `location.civic_number` | string | no |  | max 30 chars; null allowed |
| `location.street_name` | string | no |  | max 120 chars; null allowed |
| `location.town` | string | no |  | max 120 chars; null allowed |
| `location.province` | string | no |  | max 120 chars; null allowed |
| `location.postal_code` | string | no |  | max 20 chars; null allowed |
| `location.country` | string | no |  | max 120 chars; null allowed |
| `location.latitude` | number | no |  | between -90 and 90; null allowed |
| `location.longitude` | number | no |  | between -180 and 180; null allowed |
| `location.geocode_source` | string | no |  | max 20 chars; null allowed |
| `extra_dates` | object[] | no |  | max 366 entries |
| `extra_dates[].date` | date `YYYY-MM-DD` | yes |  |  |
| `extra_dates[].label` | string | no |  | max 120 chars; null allowed |
| `extra_dates[].hours` | string | no |  | max 100 chars; null allowed |
| `excluded_dates` | date `YYYY-MM-DD`[] | no |  | max 366 entries |
| `market_type` | string (enum) | no |  | one of `seasonal`, `permanent`, `pop-up` |
| `notes` | string[] | no |  | max 100 entries |
| `messages` | object[] | no |  | max 100 entries |
| `messages[].message_id` | string | no |  | max 64 chars; null allowed |
| `messages[].title` | string | no |  | max 200 chars; null allowed |
| `messages[].body` | string | no |  | max 2000 chars; null allowed |
| `messages[].type` | string (enum) | no |  | one of `info`, `warning`, `alert`; null allowed |
| `messages[].start_date` | date `YYYY-MM-DD` | no |  | null allowed |
| `messages[].end_date` | date `YYYY-MM-DD` | no |  | null allowed |
| `messages[].target_dates` | date `YYYY-MM-DD`[] | no |  | max 366 entries; null allowed |
| `messages[].is_active` | boolean | no |  | null allowed |
| `messages[].created_at` | string | no |  | max 40 chars; null allowed |
| `messages[].updated_at` | string | no |  | max 40 chars; null allowed |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `market_id` | any JSON |
| `name` | any JSON |
| `status` | any JSON |
| `start_date` | any JSON |
| `end_date` | any JSON |
| `operation_days` | any JSON |
| `hours` | any JSON |
| `cutoff_day` | any JSON |
| `cutoff_hour` | any JSON |
| `location` | any JSON |
| `extra_dates` | any JSON |
| `excluded_dates` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `market_type` | any JSON |
| `notes` | any JSON |
| `messages` | any JSON |
| `weekly_hours` | any JSON |

**Example** (`201`): `POST /api/markets/create`

Request body:

```json
[
  {
    "cutoff_day": 4,
    "cutoff_hour": 18,
    "end_date": "2027-06-14",
    "excluded_dates": [],
    "extra_dates": [
      {
        "date": "2026-12-26",
        "hours": "9am - 2pm",
        "label": "Extra Wednesday market"
      }
    ],
    "hours": "7:30am - 1:00pm",
    "location": {
      "civic_number": "665",
      "country": "Canada",
      "latitude": 45.9636,
      "longitude": -66.6431,
      "postal_code": "E3B 1K4",
      "province": "NB",
      "street_name": "George St",
      "town": "Fredericton"
    },
    "market_type": "seasonal",
    "messages": [
      {
        "body": "Show it at the stand.",
        "end_date": "2027-06-14",
        "is_active": true,
        "start_date": "2026-12-16",
        "title": "Bring your order number",
        "type": "info"
      }
    ],
    "name": "Boyce Farmers Market (alpha example)",
    "notes": [
      "Pickup at the Sweet Vanilla stand, west entrance"
    ],
    "operation_days": [
      5
    ],
    "start_date": "2026-12-16",
    "status": "Active"
  },
  "..."
]
```

Answer:

```json
{
  "data": [
    {
      "created_at": "2026-12-16T02:02:05.141285",
      "cutoff_day": 4,
      "cutoff_hour": 18,
      "end_date": "2027-06-14",
      "excluded_dates": [],
      "extra_dates": [
        "{...}"
      ],
      "hours": "7:30am - 1:00pm",
      "location": {
        "address_id": "address_1ebccc011cdc",
        "civic_number": "665",
        "country": "Canada",
        "geocode_source": "payload",
        "latitude": "45.9636",
        "longitude": "-66.6431",
        "postal_code": "E3B 1K4",
        "province": "NB",
        "street_name": "George St",
        "town": "Fredericton"
      },
      "market_id": "markets_d44d5c73c224",
      "market_type": "seasonal",
      "messages": [
        "{...}"
      ],
      "name": "Boyce Farmers Market (alpha example)",
      "notes": [
        "Pickup at the Sweet Vanilla stand, west entrance"
      ],
      "operation_days": [
        5
      ],
      "start_date": "2026-12-16",
      "status": "Active",
      "updated_at": "2026-12-16T02:02:05.141688"
    },
    "..."
  ],
  "message": "Market record(s) created successfully"
}
```

**Example error** (`400`): `POST /api/markets/create`

Request body:

```json
{
  "hours": "9-5"
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "REQUIRED",
        "field": "name",
        "message": "is required"
      },
      "..."
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### POST `/api/markets/update/<market_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `markets.update`

**Body (partial: send only what changes)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 120 chars; not blank |
| `status` | string (enum) | no |  | one of `Active`, `Inactive`; case-insensitive |
| `start_date` | date `YYYY-MM-DD` | no |  |  |
| `end_date` | date `YYYY-MM-DD` | no |  |  |
| `operation_days` | integer[] | no |  | max 7 entries |
| `hours` | string | no |  | max 100 chars; null allowed |
| `cutoff_day` | integer | no |  | min 0; max 6; digits as text also accepted; null allowed |
| `cutoff_hour` | integer | no |  | min 0; max 23; digits as text also accepted; null allowed |
| `location` | object | no |  |  |
| `location.address_id` | string | no |  | max 64 chars; null allowed |
| `location.civic_number` | string | no |  | max 30 chars; null allowed |
| `location.street_name` | string | no |  | max 120 chars; null allowed |
| `location.town` | string | no |  | max 120 chars; null allowed |
| `location.province` | string | no |  | max 120 chars; null allowed |
| `location.postal_code` | string | no |  | max 20 chars; null allowed |
| `location.country` | string | no |  | max 120 chars; null allowed |
| `location.latitude` | number | no |  | between -90 and 90; null allowed |
| `location.longitude` | number | no |  | between -180 and 180; null allowed |
| `location.geocode_source` | string | no |  | max 20 chars; null allowed |
| `extra_dates` | object[] | no |  | max 366 entries |
| `extra_dates[].date` | date `YYYY-MM-DD` | yes |  |  |
| `extra_dates[].label` | string | no |  | max 120 chars; null allowed |
| `extra_dates[].hours` | string | no |  | max 100 chars; null allowed |
| `excluded_dates` | date `YYYY-MM-DD`[] | no |  | max 366 entries |
| `market_type` | string (enum) | no |  | one of `seasonal`, `permanent`, `pop-up` |
| `notes` | string[] | no |  | max 100 entries |
| `messages` | object[] | no |  | max 100 entries |
| `messages[].message_id` | string | no |  | max 64 chars; null allowed |
| `messages[].title` | string | no |  | max 200 chars; null allowed |
| `messages[].body` | string | no |  | max 2000 chars; null allowed |
| `messages[].type` | string (enum) | no |  | one of `info`, `warning`, `alert`; null allowed |
| `messages[].start_date` | date `YYYY-MM-DD` | no |  | null allowed |
| `messages[].end_date` | date `YYYY-MM-DD` | no |  | null allowed |
| `messages[].target_dates` | date `YYYY-MM-DD`[] | no |  | max 366 entries; null allowed |
| `messages[].is_active` | boolean | no |  | null allowed |
| `messages[].created_at` | string | no |  | max 40 chars; null allowed |
| `messages[].updated_at` | string | no |  | max 40 chars; null allowed |
| `market_id` | string | no |  |  |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `market_id` | any JSON |
| `name` | any JSON |
| `status` | any JSON |
| `start_date` | any JSON |
| `end_date` | any JSON |
| `operation_days` | any JSON |
| `hours` | any JSON |
| `cutoff_day` | any JSON |
| `cutoff_hour` | any JSON |
| `location` | any JSON |
| `extra_dates` | any JSON |
| `excluded_dates` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `market_type` | any JSON |
| `notes` | any JSON |
| `messages` | any JSON |
| `weekly_hours` | any JSON |

**Example** (`200`): `POST /api/markets/update/{{market_id}}`

Request body:

```json
{
  "notes": [
    "Updated via POST"
  ]
}
```

Answer:

```json
{
  "data": {
    "created_at": "2026-12-16T02:02:05.141285",
    "cutoff_day": 4,
    "cutoff_hour": 18,
    "end_date": "2027-06-14",
    "excluded_dates": [],
    "extra_dates": [
      {
        "date": "2026-12-26",
        "hours": "9am - 2pm",
        "label": "Extra Wednesday market"
      }
    ],
    "hours": "7am - 1pm",
    "location": {
      "address_id": "address_1ebccc011cdc",
      "civic_number": "665",
      "country": "Canada",
      "geocode_source": "payload",
      "latitude": "45.9636",
      "longitude": "-66.6431",
      "postal_code": "E3B 1K4",
      "province": "NB",
      "street_name": "George St",
      "town": "Fredericton"
    },
    "market_id": "markets_d44d5c73c224",
    "market_type": "seasonal",
    "messages": [
      {
        "body": "Show it at the stand.",
        "created_at": "2026-12-16T02:02:05.141369",
        "end_date": "2027-06-14",
        "is_active": true,
        "message_id": "none_cfcef950fe9c",
        "start_date": "2026-12-16",
        "target_dates": [],
        "title": "Bring your order number",
        "type": "info",
        "updated_at": "2026-12-16T02:02:05.141377"
      }
    ],
    "name": "Boyce Farmers Market (alpha example)",
    "notes": [
      "Updated via POST"
    ],
    "operation_days": [
      5
    ],
    "start_date": "2026-12-16",
    "status": "Active",
    "updated_at": "2026-12-16T02:02:05.407593"
  },
  "message": "Market updated successfully"
}
```

### PUT `/api/markets/update/<market_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `markets.update`

**Body (partial: send only what changes)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `name` | string | no |  | max 120 chars; not blank |
| `status` | string (enum) | no |  | one of `Active`, `Inactive`; case-insensitive |
| `start_date` | date `YYYY-MM-DD` | no |  |  |
| `end_date` | date `YYYY-MM-DD` | no |  |  |
| `operation_days` | integer[] | no |  | max 7 entries |
| `hours` | string | no |  | max 100 chars; null allowed |
| `cutoff_day` | integer | no |  | min 0; max 6; digits as text also accepted; null allowed |
| `cutoff_hour` | integer | no |  | min 0; max 23; digits as text also accepted; null allowed |
| `location` | object | no |  |  |
| `location.address_id` | string | no |  | max 64 chars; null allowed |
| `location.civic_number` | string | no |  | max 30 chars; null allowed |
| `location.street_name` | string | no |  | max 120 chars; null allowed |
| `location.town` | string | no |  | max 120 chars; null allowed |
| `location.province` | string | no |  | max 120 chars; null allowed |
| `location.postal_code` | string | no |  | max 20 chars; null allowed |
| `location.country` | string | no |  | max 120 chars; null allowed |
| `location.latitude` | number | no |  | between -90 and 90; null allowed |
| `location.longitude` | number | no |  | between -180 and 180; null allowed |
| `location.geocode_source` | string | no |  | max 20 chars; null allowed |
| `extra_dates` | object[] | no |  | max 366 entries |
| `extra_dates[].date` | date `YYYY-MM-DD` | yes |  |  |
| `extra_dates[].label` | string | no |  | max 120 chars; null allowed |
| `extra_dates[].hours` | string | no |  | max 100 chars; null allowed |
| `excluded_dates` | date `YYYY-MM-DD`[] | no |  | max 366 entries |
| `market_type` | string (enum) | no |  | one of `seasonal`, `permanent`, `pop-up` |
| `notes` | string[] | no |  | max 100 entries |
| `messages` | object[] | no |  | max 100 entries |
| `messages[].message_id` | string | no |  | max 64 chars; null allowed |
| `messages[].title` | string | no |  | max 200 chars; null allowed |
| `messages[].body` | string | no |  | max 2000 chars; null allowed |
| `messages[].type` | string (enum) | no |  | one of `info`, `warning`, `alert`; null allowed |
| `messages[].start_date` | date `YYYY-MM-DD` | no |  | null allowed |
| `messages[].end_date` | date `YYYY-MM-DD` | no |  | null allowed |
| `messages[].target_dates` | date `YYYY-MM-DD`[] | no |  | max 366 entries; null allowed |
| `messages[].is_active` | boolean | no |  | null allowed |
| `messages[].created_at` | string | no |  | max 40 chars; null allowed |
| `messages[].updated_at` | string | no |  | max 40 chars; null allowed |
| `market_id` | string | no |  |  |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `market_id` | any JSON |
| `name` | any JSON |
| `status` | any JSON |
| `start_date` | any JSON |
| `end_date` | any JSON |
| `operation_days` | any JSON |
| `hours` | any JSON |
| `cutoff_day` | any JSON |
| `cutoff_hour` | any JSON |
| `location` | any JSON |
| `extra_dates` | any JSON |
| `excluded_dates` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `market_type` | any JSON |
| `notes` | any JSON |
| `messages` | any JSON |
| `weekly_hours` | any JSON |

**Example** (`200`): `PUT /api/markets/update/{{market_id}}`

Request body:

```json
{
  "end_date": "2027-06-14",
  "hours": "7am - 1pm"
}
```

Answer:

```json
{
  "data": {
    "created_at": "2026-12-16T02:02:05.141285",
    "cutoff_day": 4,
    "cutoff_hour": 18,
    "end_date": "2027-06-14",
    "excluded_dates": [],
    "extra_dates": [
      {
        "date": "2026-12-26",
        "hours": "9am - 2pm",
        "label": "Extra Wednesday market"
      }
    ],
    "hours": "7am - 1pm",
    "location": {
      "address_id": "address_1ebccc011cdc",
      "civic_number": "665",
      "country": "Canada",
      "geocode_source": "payload",
      "latitude": "45.9636",
      "longitude": "-66.6431",
      "postal_code": "E3B 1K4",
      "province": "NB",
      "street_name": "George St",
      "town": "Fredericton"
    },
    "market_id": "markets_d44d5c73c224",
    "market_type": "seasonal",
    "messages": [
      {
        "body": "Show it at the stand.",
        "created_at": "2026-12-16T02:02:05.141369",
        "end_date": "2027-06-14",
        "is_active": true,
        "message_id": "none_cfcef950fe9c",
        "start_date": "2026-12-16",
        "target_dates": [],
        "title": "Bring your order number",
        "type": "info",
        "updated_at": "2026-12-16T02:02:05.141377"
      }
    ],
    "name": "Boyce Farmers Market (alpha example)",
    "notes": [
      "Pickup at the Sweet Vanilla stand, west entrance"
    ],
    "operation_days": [
      5
    ],
    "start_date": "2026-12-16",
    "status": "Active",
    "updated_at": "2026-12-16T02:02:05.385679"
  },
  "message": "Market updated successfully"
}
```

**Example error** (`412`): `PUT /api/markets/update/{{market_id}}`

Request body:

```json
{
  "hours": "never saved"
}
```

Answer:

```json
{
  "data": {
    "current": {
      "created_at": "2026-12-16T02:02:05.141285",
      "cutoff_day": "4",
      "cutoff_hour": "18",
      "end_date": "2027-06-14",
      "excluded_dates": [],
      "extra_dates": [
        "{...}"
      ],
      "hours": "7:30am - 1:00pm",
      "location": {
        "address_id": "address_3af1db3c3a4b",
        "civic_number": "665",
        "country": "Canada",
        "geocode_source": "payload",
        "latitude": "45.9636",
        "longitude": "-66.6431",
        "postal_code": "E3B 1K4",
        "province": "NB",
        "street_name": "George St",
        "town": "Fredericton"
      },
      "market_id": "markets_d44d5c73c224",
      "market_type": "seasonal",
      "messages": [
        "{...}"
      ],
      "name": "Boyce Farmers Market (alpha example)",
      "notes": [
        "Updated via POST"
      ],
      "operation_days": [
        "5"
      ],
      "start_date": "2026-12-16",
      "status": "Active",
      "updated_at": "2026-12-16T02:02:05.468976"
    },
    "current_etag": "\"2026-12-16T02:02:05.468976\""
  },
  "error_code": "VERSION_CONFLICT",
  "message": "This market was changed by someone else: reload it and try again"
}
```


## Orders

**Order creation (`POST /api/orders/create`).** The server prices every line itself: catalogue prices are read from the item master and a price in the payload is never trusted (a catalogue `item_id` or `option_id` that does not exist is `422`). A storefront-created order is always `Draft`; only a staff or admin-key caller may set another status on create. Fields the body does not declare are rejected on routes with a schema. The answer is the stored order plus **`access_token`, shown once**: the storefront must keep it, because it is the only credential (`X-Order-Token`) for that order and is never recoverable. Orders created by staff carry no usable token; use an order-view link token instead.

**Lines.** `orderItems[]` entries carry `item_id`, `option_id`, `quantity`, and optional `customizations` (see Items). Special lines: `item_id: "tip"` (`option_id` is the label, `price` the amount; one entry point, `PUT /api/orders/update/<id>/tip`; not discounted; taxable only if the tenant says so) and `item_id: "discount"` (an ad-hoc reduction, price usually negative; accepted from a signed-in staff session or the tenant admin key (whatever role the route needs), never from the storefront key or an order-view token). Items marked `is_available: false` cannot be added (`422 ITEM_UNAVAILABLE`); a line the order already holds is kept.

**Promo code.** `discount_ids` takes at most one id (`422` otherwise). Resolve a code to an id first with `GET /api/discounts/lookup?code=<code>`. On update the key is optional: present with an id replaces, present and empty clears, absent leaves it.

**Client.** `POST /api/orders/create` needs an existing `client_id`: an unknown one is `404`.

**Delivery.** `delivery_method` is `Pickup` or `Delivery`. A delivery needs an address; coordinates in the payload are used as given, otherwise the address is geocoded when it is new or changed. An address farther than the tenant's `max_distance_km` is refused with `422 OUTSIDE_DELIVERY_AREA` (create, address edits and the items edit; a pickup is never checked); a failed lookup falls back to the tenant's default delivery fee. `delivery_date` must be today (a future time) or later in the tenant's time zone.

**Editing.** `PUT /api/orders/update/<id>` is the general update; `PUT .../items` (items, delivery switch, promo code; admin key or an order-view token of scope `full`) and `PUT .../tip` (scope `pay` or `full`) are the narrow ones. Items and tip edits need the order to be `Draft` (`409` otherwise) and refresh the linked invoice. `DELETE /api/orders/cancel/<id>` cancels (soft); `Delivered` and `Completed` orders cannot be cancelled.

**Order-view tokens.** `GET /api/orders/<id>/link-token` mints a token for a customer link; the requested `scope` is capped at the tenant's `order_self_service_mode`, and the answer carries the effective `scope`. Admin key or staff `MANAGER`+ only, never the storefront key.

**List.** `GET /api/orders/list` filters `status`, `client_id`, `source`, `delivery_method`, a creation window (`from`, `to`) and a delivery window (`delivery_date_from`, `delivery_date_to`), `q` over `order_id`, `order_number`; sorts by `created_at`, `delivery_date`, `order_number`, `status`. Each row also carries `client_name`.

**Release stale drafts.** `POST /api/orders/release-stale-drafts` (feature `inventory`): body `{older_than_days?: 1..365, dry_run?: bool}`; cancels Draft orders untouched longer than that (default `inventory.draft_hold_days`, 7) that still hold tracked stock, returning it. Answer: `{older_than_days, dry_run, released: [{order_id, order_number, last_touched}], failed: [{order_id, error}]}`. Nothing calls it automatically.

**Bulk status** (tenant feature `bulk_order_status`, off by default: `403 FEATURE_DISABLED` otherwise)**.** `PUT /api/orders/bulk-status` (`PATCH` and `POST` too; MANAGER and above) takes `{order_ids: [..up to 100], status}` and moves each order the way `PATCH /api/orders/status/<id>` would: the same flow rules, balance and prep-gate checks, audit event and, for `Canceled`, the same clean-up (links revoked, stock returned). It is partial success: the answer is `200` with `updated[]` (`{order_id, status}`) and `errors[]` (`{order_id, error, error_code}`: unknown order, a step the flow does not allow, a balance owed); orders that can take the status change even when others cannot. Another tenant's order is reported as not found.

**Prep queue (feature `order_board`).** `GET /api/orders/prep-queue?date=YYYY-MM-DD` (default today in the tenant's time zone; `delivery_method=pickup|delivery`, `prep_status=pending|in_prep|ready`; any other query parameter is `400`) lists the orders due that day that are Confirmed, Deposit Received, Payment Received, In Preparation, Ready for pick-up or Ready for delivery, earliest `delivery_date` first, each with `items[]` (name, option, quantity, flavour selections), `delivery_note`, `status` and `prep_status`. `counts` is the day's `pending` / `in_prep` / `ready` tally and ignores the `prep_status` filter. `PATCH /api/orders/<id>/prep-status` (`PUT` and `POST` too; VIEWER and above) sets `{prep_status}` to any of the three values (a mis-tap can be undone); it never changes the order's `status`, is audited (`order_prep_status_changed`), and is `409` for an order that is not in the queue (a Draft, a Canceled order, one already out the door). Every order record now carries `prep_status` (`pending` for orders made before this existed). Orders carry no market, so the queue has no market filter. Both routes are `403 FEATURE_DISABLED` while `order_board` is off.

**Market.** `market_id` (optional, a market of the tenant) can be sent on create and on the delivery-details update; an unknown id is `404`, `null` or an empty value clears it. Every order read returns `market_id` (`null` when none) and `GET /api/orders/list` filters `?market_id=`.

Mounted at `/api/orders` (`/api/v1/orders` is the same route).

### GET `/api/orders/<field>/<value>`

The one read route. `field` and `value` come from the URL, or are fixed by an alias; `/list` is the
alias with neither: every record, through the same filters, order and paging.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Same view also at:** `/api/orders/client_id/<value>`, `/api/orders/id/<value>`, `/api/orders/list`, `/api/orders/list/<value>`, `/api/orders/list/client/<value>`, `/api/orders/order_number/<value>`, `/api/orders/status/<value>`
- **Operation id:** `orders.find`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `order_id`, `order_number` |
| `status` | exact-match filter on `status` |
| `client_id` | exact-match filter on `client_id` |
| `source` | exact-match filter on `source` |
| `market_id` | exact-match filter on `market_id` |
| `sort` | one of `created_at`, `delivery_date`, `order_number`, `status` |
| `order` | `asc` (default) or `desc` |
| `from` | ISO date `YYYY-MM-DD`, inclusive: only records created on or after it (400 when not a date) |
| `to` | ISO date `YYYY-MM-DD`, inclusive: only records created on or before it (400 when not a date) |
| `delivery_date_from` | ISO date, inclusive: only orders with a delivery date on or after it |
| `delivery_date_to` | ISO date, inclusive: only orders with a delivery date on or before it |
| `delivery_method` | `Delivery` or `Pickup`: only orders of that method |
| `exact` | `true`: an exact match on the looked-up value instead of a contains match (`1`, `true`, `yes`) |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `client_id` | any JSON |
| `status` | any JSON |
| `delivery_address` | any JSON |
| `orderItems` | any JSON |
| `order_id` | any JSON |
| `order_number` | any JSON |
| `discount_ids` | any JSON |
| `delivery_note` | any JSON |
| `delivery_date` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `delivery_method` | any JSON |
| `ovverride` | any JSON |
| `source` | any JSON |
| `allow_partial_payment` | any JSON |
| `prep_status` | any JSON |
| `market_id` | any JSON |

**Example** (`200`): `GET /api/orders/id/{{order_id}}`

Answer:

```json
{
  "data": {
    "allow_partial_payment": false,
    "client_id": "clients_5454bb2afa6a",
    "created_at": "2026-12-16T02:02:13.525008",
    "delivery_address": null,
    "delivery_date": null,
    "delivery_method": "Pickup",
    "delivery_note": null,
    "discount_ids": [],
    "orderItems": [
      {
        "is_taxable": false,
        "item_id": "tip",
        "option_id": "5",
        "price": "5",
        "quantity": 1
      }
    ],
    "order_id": "orders_3a04ea518c9e",
    "order_number": "NH-261216-08214",
    "ovverride": [],
    "source": "in-store",
    "status": "Draft",
    "updated_at": "2026-12-16T02:02:13.525585"
  },
  "message": "Order retrieved"
}
```

**Example error** (`404`): `GET /api/orders/id/orders_missing`

Answer:

```json
{
  "data": null,
  "message": "Order not found"
}
```

### GET `/api/orders/<order_id>/link-token`

Mint a derived order-view token (a second form of X-Order-Token). Never reachable with the storefront key.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `orders.link_token`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `exp` | Unix time (seconds) at which the token expires: in the future and within the configured maximum lifetime |
| `scope` | `read`, `pay` or `full` (default `read`) |

**Example** (`200`): `GET /api/orders/{{order_id}}/link-token`

Answer:

```json
{
  "data": {
    "order_link_token": "<redacted>",
    "scope": "read"
  },
  "message": "Order-view link token issued"
}
```

**Example error** (`400`): `GET /api/orders/{{order_id}}/link-token`

Answer:

```json
{
  "data": null,
  "message": "scope must be one of: read, pay, full"
}
```

### POST `/api/orders/<order_id>/override-address`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `orders.override_address`

**Body (`AddressBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `delivery_address` | any JSON | yes |  |  |

### PUT `/api/orders/<order_id>/override-address`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `orders.override_address`

**Body (`AddressBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `delivery_address` | any JSON | yes |  |  |

### POST `/api/orders/<order_id>/override-items`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `orders.override_items`

**Body (`OverrideItemsBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `items` | any JSON[] | yes |  | max 200 entries |

### PUT `/api/orders/<order_id>/override-items`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `orders.override_items`

**Body (`OverrideItemsBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `items` | any JSON[] | yes |  | max 200 entries |

**Example error** (`400`): `PUT /api/orders/{{order_id}}/override-items`

Request body:

```json
{
  "items": []
}
```

Answer:

```json
{
  "data": null,
  "message": "items are required"
}
```

### POST `/api/orders/<order_id>/override-status`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `orders.override_status`

**Body (`OverrideStatusBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `override_status` | string (enum) | yes |  | one of `Draft`, `Placed`, `Confirmed`, `Deposit Received`, `Payment Received`, `Canceled`, `In Preparation`, `Ready for pick-up`, `Ready for delivery`, `In Transit`, `Delivered`, `Completed` |

### PUT `/api/orders/<order_id>/override-status`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `orders.override_status`

**Body (`OverrideStatusBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `override_status` | string (enum) | yes |  | one of `Draft`, `Placed`, `Confirmed`, `Deposit Received`, `Payment Received`, `Canceled`, `In Preparation`, `Ready for pick-up`, `Ready for delivery`, `In Transit`, `Delivered`, `Completed` |

### PATCH `/api/orders/<order_id>/override-status`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `orders.override_status`

**Body (`OverrideStatusBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `override_status` | string (enum) | yes |  | one of `Draft`, `Placed`, `Confirmed`, `Deposit Received`, `Payment Received`, `Canceled`, `In Preparation`, `Ready for pick-up`, `Ready for delivery`, `In Transit`, `Delivered`, `Completed` |

### POST `/api/orders/<order_id>/partial-payment`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `orders.partial_payment`

### PUT `/api/orders/<order_id>/partial-payment`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `orders.partial_payment`

### PATCH `/api/orders/<order_id>/partial-payment`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `orders.partial_payment`

**Example** (`200`): `PATCH /api/orders/{{order_id}}/partial-payment`

Request body:

```json
{
  "allow_partial_payment": true
}
```

Answer:

```json
{
  "data": {
    "allow_partial_payment": true,
    "client_id": "clients_5454bb2afa6a",
    "created_at": "2026-12-16T02:02:13.525008",
    "delivery_address": null,
    "delivery_date": null,
    "delivery_method": "Pickup",
    "delivery_note": null,
    "discount_ids": [],
    "orderItems": [
      {
        "is_taxable": false,
        "item_id": "tip",
        "option_id": "5",
        "price": "5",
        "quantity": 1
      }
    ],
    "order_id": "orders_3a04ea518c9e",
    "order_number": "NH-261216-08214",
    "ovverride": [],
    "source": "in-store",
    "status": "Draft",
    "updated_at": "2026-12-16T02:02:14.347375"
  },
  "message": "Partial payment flag set to True"
}
```

### POST `/api/orders/<order_id>/prep-status`

pending / in_prep / ready: the kitchen's own marker. Never changes the order's `status`.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `orders.prep_status`

### PUT `/api/orders/<order_id>/prep-status`

pending / in_prep / ready: the kitchen's own marker. Never changes the order's `status`.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `orders.prep_status`

### PATCH `/api/orders/<order_id>/prep-status`

pending / in_prep / ready: the kitchen's own marker. Never changes the order's `status`.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `orders.prep_status`

### GET `/api/orders/address/<order_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `orders.address`

### POST `/api/orders/bulk-status`

One status for up to 100 orders. Partial success: `updated[]` and `errors[]` (always 200 when the request itself is valid).

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `orders.bulk_status`

### PUT `/api/orders/bulk-status`

One status for up to 100 orders. Partial success: `updated[]` and `errors[]` (always 200 when the request itself is valid).

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `orders.bulk_status`

### PATCH `/api/orders/bulk-status`

One status for up to 100 orders. Partial success: `updated[]` and `errors[]` (always 200 when the request itself is valid).

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `orders.bulk_status`

### GET `/api/orders/can_cancel/<order_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `orders.can_cancel`

**Example** (`200`): `GET /api/orders/can_cancel/{{order_id}}`

Answer:

```json
{
  "data": {
    "can_cancel": true
  },
  "message": "Can cancel"
}
```

### GET `/api/orders/can_update_items/<order_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `orders.can_update_items`

**Example** (`200`): `GET /api/orders/can_update_items/{{order_id}}`

Answer:

```json
{
  "data": {
    "can_update": true
  },
  "message": "Can update items"
}
```

### DELETE `/api/orders/cancel/<order_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `orders.delete`

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `client_id` | any JSON |
| `status` | any JSON |
| `delivery_address` | any JSON |
| `orderItems` | any JSON |
| `order_id` | any JSON |
| `order_number` | any JSON |
| `discount_ids` | any JSON |
| `delivery_note` | any JSON |
| `delivery_date` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `delivery_method` | any JSON |
| `ovverride` | any JSON |
| `source` | any JSON |
| `allow_partial_payment` | any JSON |
| `prep_status` | any JSON |
| `market_id` | any JSON |

**Example** (`200`): `DELETE /api/orders/cancel/{{second_order_id}}`

Answer:

```json
{
  "data": {
    "allow_partial_payment": false,
    "client_id": "clients_5454bb2afa6a",
    "created_at": "2026-12-16T02:02:13.562634",
    "delivery_address": null,
    "delivery_date": null,
    "delivery_method": "Pickup",
    "delivery_note": null,
    "discount_ids": [],
    "orderItems": [
      {
        "is_taxable": false,
        "item_id": "tip",
        "option_id": "5",
        "price": "5",
        "quantity": 1
      }
    ],
    "order_id": "orders_d327f890b906",
    "order_number": "NH-261216-96494",
    "ovverride": [],
    "source": "in-store",
    "status": "Canceled",
    "updated_at": "2026-12-16T02:02:14.501476"
  },
  "message": "Order deleted successfully"
}
```

**Example error** (`400`): `DELETE /api/orders/cancel/{{second_order_id}}`

Answer:

```json
{
  "data": null,
  "message": "Order cannot be canceled after it is in a Ready state or beyond."
}
```

### GET `/api/orders/count/<client_id>/<status>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `orders.count`

**Example** (`200`): `GET /api/orders/count/{{client_id}}/Draft`

Answer:

```json
{
  "data": {
    "count": 2
  },
  "message": "Order count retrieved"
}
```

### POST `/api/orders/create`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER); storefront key.
- **Operation id:** `orders.create`

**Body (`CreateOrder`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `delivery_method` | string | no |  | max 40 chars |
| `delivery_date` | string | no |  | max 40 chars; null allowed |
| `delivery_note` | string | no |  | max 2000 chars; null allowed |
| `delivery_address` | any JSON | no |  | null allowed |
| `discount_ids` | string[] | no |  | max 10 entries; duplicates dropped |
| `market_id` | string | no |  | max 64 chars; null allowed |
| `order_id` | string | no |  | null allowed |
| `client_id` | string | yes |  | max 64 chars; not blank |
| `orderItems` | any JSON[] | yes |  | max 200 entries |
| `order_status` | string | no |  | max 40 chars |
| `allow_partial_payment` | boolean | no |  |  |
| `source` | string | no |  | max 40 chars |
| `order_total` | any JSON | no |  | null allowed |

**Example** (`201`): `POST /api/orders/create`

Request body:

```json
{
  "client_id": "clients_5454bb2afa6a",
  "delivery_method": "Pickup",
  "orderItems": [
    {
      "item_id": "tip",
      "option_id": "5",
      "price": 5,
      "quantity": 1
    }
  ]
}
```

Answer:

```json
{
  "data": {
    "access_token": "<redacted>",
    "allow_partial_payment": false,
    "client_id": "clients_5454bb2afa6a",
    "created_at": "2026-12-16T02:02:13.525008",
    "delivery_address": null,
    "delivery_date": null,
    "delivery_method": "Pickup",
    "delivery_note": null,
    "discount_ids": [],
    "orderItems": [
      {
        "is_taxable": false,
        "item_id": "tip",
        "option_id": "5",
        "price": "5",
        "quantity": 1
      }
    ],
    "order_id": "orders_3a04ea518c9e",
    "order_number": "NH-261216-08214",
    "ovverride": [],
    "source": "in-store",
    "status": "Draft",
    "updated_at": "2026-12-16T02:02:13.525585"
  },
  "message": "Order created successfully"
}
```

**Example error** (`400`): `POST /api/orders/create`

Request body:

```json
{
  "orderItems": [
    {
      "item_id": "tip",
      "option_id": "5",
      "price": 5,
      "quantity": 1
    }
  ]
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "REQUIRED",
        "field": "client_id",
        "message": "is required"
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### GET `/api/orders/full/<order_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER); storefront key.
- **Operation id:** `orders.full`

**Example** (`200`): `GET /api/orders/full/{{order_id}}`

Answer:

```json
{
  "data": {
    "client": {
      "billing_address": {
        "address_id": "address_f516aee312fc",
        "civic_number": "1",
        "country": "Canada",
        "geocode_source": "",
        "latitude": "",
        "longitude": "",
        "postal_code": "E1E 1E1",
        "province": "NB",
        "street_name": "A St",
        "town": "Moncton"
      },
      "billing_same_as_delivery": false,
      "client_id": "clients_5454bb2afa6a",
      "client_type": "individual",
      "created_at": "2026-12-16T02:02:13.483534",
      "credit_balance": "0",
      "email": "olga.1797400933476@example.test",
      "first_name": "Olga",
      "last_name": "Orders",
      "notes": [
        "{...}"
      ],
      "phone_number": "5065550155",
      "status": "active",
      "tenant_id": "a",
      "updated_at": "2026-12-16T02:02:13.487696"
    },
    "invoices": null,
    "items": [
      {
        "category_id": "tip",
        "discounted_subtotal": "5.00",
        "discounts": [],
        "is_taxable": false,
        "item_id": "tip",
        "name": "Tip",
        "option_id": "5",
        "option_name": "5",
        "quantity": 1,
        "subtotal": "5.00",
        "tax": "0.00",
        "taxes": [],
        "unit_price": "5.00"
      }
    ],
    "order": {
      "access_token_hash": "<redacted>",
      "active_order_link_exp": null,
      "allow_partial_payment": false,
      "client_id": "clients_5454bb2afa6a",
      "created_at": "2026-12-16T02:02:13.525008",
      "delivery_address": null,
      "delivery_date": null,
      "delivery_method": "Pickup",
      "delivery_note": null,
      "discount_ids": [],
      "orderItems": [
        "{...}"
      ],
      "order_id": "orders_3a04ea518c9e",
      "order_number": "NH-261216-08214",
      "ovverride": [],
      "source": "in-store",
      "status": "Draft",
      "tenant_id": "a",
      "updated_at": "2026-12-16T02:02:13.525585"
    },
    "payments": [],
    "summary": {
      "balance_due": "5.00",
      "charge_amount": "0.00",
      "charge_type": "",
      "currency": "CAD",
      "discount_total": "0.00",
      "discounted_subtotal": "5.00",
      "non_taxable_subtotal": "5.00",
      "payment_total": "0.00",
      "pre_discount_total": "5.00",
      "tax": "0.00",
      "taxable_subtotal": "0.00",
      "taxes": [],
      "tip_amount": "5.00",
      "tip_tax": "0.00",
      "total_after_charge": "5.00",
      "total_before_charge": "5.00",
      "total_before_tip": "0.00"
    }
  },
  "message": "Full order retrieved successfully"
}
```

**Example error** (`403`): `GET /api/orders/full/{{order_id}}`

Answer:

```json
{
  "data": null,
  "message": "Unauthorized"
}
```

### GET `/api/orders/items/<order_id>`

The catalogue items the order's lines are for.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `orders.items`

### GET `/api/orders/list/items/<item_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `orders.by_item`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `order_id`, `order_number` |
| `status` | exact-match filter on `status` |
| `client_id` | exact-match filter on `client_id` |
| `source` | exact-match filter on `source` |
| `market_id` | exact-match filter on `market_id` |
| `sort` | one of `created_at`, `delivery_date`, `order_number`, `status` |
| `order` | `asc` (default) or `desc` |
| `from` | ISO date `YYYY-MM-DD`, inclusive: only records created on or after it (400 when not a date) |
| `to` | ISO date `YYYY-MM-DD`, inclusive: only records created on or before it (400 when not a date) |
| `delivery_date_from` | ISO date, inclusive: only orders with a delivery date on or after it |
| `delivery_date_to` | ISO date, inclusive: only orders with a delivery date on or before it |
| `delivery_method` | `Delivery` or `Pickup`: only orders of that method |

### GET `/api/orders/next_statuses/<order_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `orders.next_statuses`

**Example** (`200`): `GET /api/orders/next_statuses/{{order_id}}`

Answer:

```json
{
  "data": [],
  "message": "Next statuses retrieved"
}
```

### GET `/api/orders/overview`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `orders.overview`

**Example** (`200`): `GET /api/orders/overview`

Answer:

```json
{
  "data": {
    "status_counts": {
      "Canceled": 2,
      "Completed": 0,
      "Confirmed": 1,
      "Delivered": 0,
      "Deposit Received": 0,
      "Draft": 3,
      "In Preparation": 1,
      "In Transit": 0,
      "Payment Received": 0,
      "Placed": 0,
      "Ready for delivery": 0,
      "Ready for pick-up": 0,
      "src.models.constants": 0
    },
    "total_items": 6,
    "total_orders": 7,
    "total_value": "210"
  },
  "message": "Orders overview retrieved"
}
```

### GET `/api/orders/prep-queue`

The day's orders (`?date=YYYY-MM-DD`, default today in the tenant's zone) in production order, with what to make; `?delivery_method`, `?prep_status`.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `orders.prep_queue`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `delivery_method` | `Delivery` or `Pickup`: only orders of that method |
| `prep_status` | see the route description |
| `date` | see the route description |

### POST `/api/orders/release-stale-drafts`

Cancel abandoned Draft orders that still hold tracked stock (`inventory` feature). `{older_than_days?, dry_run?}`.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `orders.release_stale_drafts`

**Body (`ReleaseDrafts`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `older_than_days` | integer | no |  | min 1; max 365; digits as text also accepted |
| `dry_run` | boolean | no |  |  |

**Example** (`200`): `POST /api/orders/release-stale-drafts`

Request body:

```json
{
  "dry_run": true
}
```

Answer:

```json
{
  "data": {
    "dry_run": true,
    "failed": [],
    "older_than_days": 7,
    "released": []
  },
  "message": "Stale drafts processed"
}
```

### POST `/api/orders/status/<order_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `orders.set_status`

**Body (`StatusBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `status` | string (enum) | yes |  | one of `Draft`, `Placed`, `Confirmed`, `Deposit Received`, `Payment Received`, `Canceled`, `In Preparation`, `Ready for pick-up`, `Ready for delivery`, `In Transit`, `Delivered`, `Completed` |

### PUT `/api/orders/status/<order_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `orders.set_status`

**Body (`StatusBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `status` | string (enum) | yes |  | one of `Draft`, `Placed`, `Confirmed`, `Deposit Received`, `Payment Received`, `Canceled`, `In Preparation`, `Ready for pick-up`, `Ready for delivery`, `In Transit`, `Delivered`, `Completed` |

### PATCH `/api/orders/status/<order_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `orders.set_status`

**Body (`StatusBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `status` | string (enum) | yes |  | one of `Draft`, `Placed`, `Confirmed`, `Deposit Received`, `Payment Received`, `Canceled`, `In Preparation`, `Ready for pick-up`, `Ready for delivery`, `In Transit`, `Delivered`, `Completed` |

**Example** (`200`): `PATCH /api/orders/status/{{order_id}}`

Request body:

```json
{
  "status": "Placed"
}
```

Answer:

```json
{
  "data": {
    "order_id": "orders_3a04ea518c9e",
    "status": "Placed"
  },
  "message": "Order status updated"
}
```

**Example error** (`400`): `PATCH /api/orders/status/{{order_id}}`

Request body:

```json
{
  "status": "Weird"
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "INVALID_VALUE",
        "field": "status",
        "message": "must be one of: Draft, Placed, Confirmed, Deposit Received, Payment Received, Canceled, In Prepar..."
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### POST `/api/orders/update/<order_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER); storefront key.
- **Operation id:** `orders.edit`

**Body (`UpdateOrder`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `delivery_method` | string | no |  | max 40 chars |
| `delivery_date` | string | no |  | max 40 chars; null allowed |
| `delivery_note` | string | no |  | max 2000 chars; null allowed |
| `delivery_address` | any JSON | no |  | null allowed |
| `discount_ids` | string[] | no |  | max 10 entries; duplicates dropped |
| `market_id` | string | no |  | max 64 chars; null allowed |
| `order_id` | string | no |  | null allowed |
| `orderItems` | any JSON[] | yes |  | max 200 entries |

### PUT `/api/orders/update/<order_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER); storefront key.
- **Operation id:** `orders.edit`

**Body (`UpdateOrder`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `delivery_method` | string | no |  | max 40 chars |
| `delivery_date` | string | no |  | max 40 chars; null allowed |
| `delivery_note` | string | no |  | max 2000 chars; null allowed |
| `delivery_address` | any JSON | no |  | null allowed |
| `discount_ids` | string[] | no |  | max 10 entries; duplicates dropped |
| `market_id` | string | no |  | max 64 chars; null allowed |
| `order_id` | string | no |  | null allowed |
| `orderItems` | any JSON[] | yes |  | max 200 entries |

**Example** (`200`): `PUT /api/orders/update/{{order_id}}`

Request body:

```json
{
  "delivery_method": "Pickup",
  "orderItems": [
    {
      "item_id": "tip",
      "option_id": "5",
      "price": 5,
      "quantity": 1
    }
  ]
}
```

Answer:

```json
{
  "data": {
    "client": {
      "billing_address": {
        "address_id": "address_f516aee312fc",
        "civic_number": "1",
        "country": "Canada",
        "geocode_source": "",
        "latitude": "",
        "longitude": "",
        "postal_code": "E1E 1E1",
        "province": "NB",
        "street_name": "A St",
        "town": "Moncton"
      },
      "billing_same_as_delivery": false,
      "client_id": "clients_5454bb2afa6a",
      "client_type": "individual",
      "created_at": "2026-12-16T02:02:13.483534",
      "credit_balance": "0",
      "email": "olga.1797400933476@example.test",
      "first_name": "Olga",
      "last_name": "Orders",
      "notes": [
        "{...}"
      ],
      "phone_number": "5065550155",
      "status": "active",
      "tenant_id": "a",
      "updated_at": "2026-12-16T02:02:13.487696"
    },
    "invoices": null,
    "items": [
      {
        "category_id": "tip",
        "discounted_subtotal": "5.00",
        "discounts": [],
        "is_taxable": false,
        "item_id": "tip",
        "name": "Tip",
        "option_id": "5",
        "option_name": "5",
        "quantity": 1,
        "subtotal": "5.00",
        "tax": "0.00",
        "taxes": [],
        "unit_price": "5.00"
      }
    ],
    "order": {
      "access_token_hash": "<redacted>",
      "active_order_link_exp": null,
      "allow_partial_payment": false,
      "client_id": "clients_5454bb2afa6a",
      "created_at": "2026-12-16T02:02:13.525008",
      "delivery_address": null,
      "delivery_date": null,
      "delivery_method": "Pickup",
      "delivery_note": null,
      "discount_ids": [],
      "orderItems": [
        "{...}"
      ],
      "order_id": "orders_3a04ea518c9e",
      "order_number": "NH-261216-08214",
      "ovverride": [],
      "source": "in-store",
      "status": "Draft",
      "tenant_id": "a",
      "updated_at": "2026-12-16T02:02:14.242528"
    },
    "payments": [],
    "summary": {
      "balance_due": "5.00",
      "charge_amount": "0.00",
      "charge_type": "",
      "currency": "CAD",
      "discount_total": "0.00",
      "discounted_subtotal": "5.00",
      "non_taxable_subtotal": "5.00",
      "payment_total": "0.00",
      "pre_discount_total": "5.00",
      "tax": "0.00",
      "taxable_subtotal": "0.00",
      "taxes": [],
      "tip_amount": "5.00",
      "tip_tax": "0.00",
      "total_after_charge": "5.00",
      "total_before_charge": "5.00",
      "total_before_tip": "0.00"
    }
  },
  "message": "Order updated successfully"
}
```

**Example error** (`400`): `PUT /api/orders/update/{{order_id}}`

Request body:

```json
{
  "oops": 1,
  "orderItems": [
    {
      "item_id": "tip",
      "option_id": "5",
      "price": 5,
      "quantity": 1
    }
  ]
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "UNKNOWN_FIELD",
        "field": "oops",
        "message": "is not a field of this resource"
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### POST `/api/orders/update/<order_id>/address`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `orders.edit_address`

**Body (`AddressBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `delivery_address` | any JSON | yes |  |  |

### PUT `/api/orders/update/<order_id>/address`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `orders.edit_address`

**Body (`AddressBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `delivery_address` | any JSON | yes |  |  |

### POST `/api/orders/update/<order_id>/items`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER); storefront key.
- **Operation id:** `orders.edit_items`

**Body (`UpdateItems`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `delivery_method` | string | no |  | max 40 chars |
| `delivery_date` | string | no |  | max 40 chars; null allowed |
| `delivery_note` | string | no |  | max 2000 chars; null allowed |
| `delivery_address` | any JSON | no |  | null allowed |
| `discount_ids` | string[] | no |  | max 10 entries; duplicates dropped |
| `market_id` | string | no |  | max 64 chars; null allowed |
| `order_id` | string | no |  | null allowed |
| `orderItems` | any JSON[] | no |  | max 200 entries |

### PUT `/api/orders/update/<order_id>/items`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER); storefront key.
- **Operation id:** `orders.edit_items`

**Body (`UpdateItems`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `delivery_method` | string | no |  | max 40 chars |
| `delivery_date` | string | no |  | max 40 chars; null allowed |
| `delivery_note` | string | no |  | max 2000 chars; null allowed |
| `delivery_address` | any JSON | no |  | null allowed |
| `discount_ids` | string[] | no |  | max 10 entries; duplicates dropped |
| `market_id` | string | no |  | max 64 chars; null allowed |
| `order_id` | string | no |  | null allowed |
| `orderItems` | any JSON[] | no |  | max 200 entries |

**Example** (`200`): `PUT /api/orders/update/{{order_id}}/items`

Request body:

```json
{
  "delivery_method": "Pickup"
}
```

Answer:

```json
{
  "data": {
    "balance_due": "5.00",
    "delivery_date": null,
    "delivery_method": "Pickup",
    "discount_ids": [],
    "orderItems": [
      {
        "is_taxable": false,
        "item_id": "tip",
        "option_id": "5",
        "price": "5",
        "quantity": 1
      }
    ],
    "order_id": "orders_3a04ea518c9e",
    "order_total": "5.00",
    "summary": {
      "balance_due": "5.00",
      "currency": "CAD",
      "discount_total": "0.00",
      "discounted_subtotal": "5.00",
      "pre_discount_total": "5.00",
      "tax": "0.00",
      "taxes": [],
      "total_after_charge": "5.00",
      "total_before_charge": "5.00"
    }
  },
  "message": "Order updated successfully"
}
```

### POST `/api/orders/update/<order_id>/tip`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER); storefront key.
- **Operation id:** `orders.edit_tip`

**Body (`TipBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `tip_amount` | decimal (number or string) | yes |  | min 0 |
| `order_id` | string | no |  | null allowed |

### PUT `/api/orders/update/<order_id>/tip`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER); storefront key.
- **Operation id:** `orders.edit_tip`

**Body (`TipBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `tip_amount` | decimal (number or string) | yes |  | min 0 |
| `order_id` | string | no |  | null allowed |

**Example** (`200`): `PUT /api/orders/update/{{order_id}}/tip`

Request body:

```json
{
  "tip_amount": 8
}
```

Answer:

```json
{
  "data": {
    "balance_due": "8.00",
    "order_id": "orders_3a04ea518c9e",
    "order_total": "8.00",
    "summary": {
      "balance_due": "8.00",
      "currency": "CAD",
      "discount_total": "0.00",
      "discounted_subtotal": "8.00",
      "pre_discount_total": "8.00",
      "tax": "0.00",
      "taxes": [],
      "total_after_charge": "8.00",
      "total_before_charge": "8.00"
    },
    "tip_amount": "8"
  },
  "message": "Tip updated"
}
```

**Example error** (`400`): `PUT /api/orders/update/{{order_id}}/tip`

Request body:

```json
{
  "tip_amount": -1
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "INVALID_VALUE",
        "field": "tip_amount",
        "message": "must be at least 0"
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```


## Preorders (storefront)

`POST /api/preorders/create` is the storefront's checkout: it creates the client and the order together. The order part is validated like `POST /api/orders/create` (catalogue prices are read from the item master, never the payload; fields it does not know, such as the storefront's `order_total`, are ignored; the order is always `Draft`). If `client.client_id` is sent, that client is reused **only when the contact details sent (`email` or `phone_number`) match the stored client**; otherwise a new client is created and the existing one is untouched (a later merge reconciles duplicates). The staff admin key reuses `client_id` unconditionally. A new client takes only `first_name`, `last_name`, `email`, `phone_number`, `billing_address`, `billing_same_as_delivery`, `client_type`. The answer carries the one-time `access_token` for the order. Fire-and-forget confirmation email unless the body sets `suppress_confirmation: true` or the tenant setting `email.send_order_confirmation` is off.

Mounted at `/api/preorders` (`/api/v1/preorders` is the same route).

### POST `/api/preorders/create`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER); storefront key.
- **Operation id:** `preorders.create`

**Body (`Preorder`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `client` | any JSON | yes |  |  |
| `order` | any JSON | yes |  |  |
| `suppress_confirmation` | boolean | no |  |  |

**Body (`CreateOrder`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `delivery_method` | string | no |  | max 40 chars |
| `delivery_date` | string | no |  | max 40 chars; null allowed |
| `delivery_note` | string | no |  | max 2000 chars; null allowed |
| `delivery_address` | any JSON | no |  | null allowed |
| `discount_ids` | string[] | no |  | max 10 entries; duplicates dropped |
| `market_id` | string | no |  | max 64 chars; null allowed |
| `order_id` | string | no |  | null allowed |
| `client_id` | string | yes |  | max 64 chars; not blank |
| `orderItems` | any JSON[] | yes |  | max 200 entries |
| `order_status` | string | no |  | max 40 chars |
| `allow_partial_payment` | boolean | no |  |  |
| `source` | string | no |  | max 40 chars |
| `order_total` | any JSON | no |  | null allowed |

**Example** (`201`): `POST /api/preorders/create`

Request body:

```json
{
  "client": {
    "billing_address": {
      "civic_number": "1",
      "postal_code": "E1E 1E1",
      "province": "NB",
      "street_name": "A St",
      "town": "Moncton"
    },
    "email": "pia.1797400934540@example.test",
    "first_name": "Pia",
    "last_name": "Preorder",
    "phone_number": "5065550133"
  },
  "order": {
    "delivery_method": "Pickup",
    "orderItems": [
      {
        "item_id": "tip",
        "option_id": "5",
        "price": 5,
        "quantity": 1
      }
    ]
  }
}
```

Answer:

```json
{
  "data": {
    "access_token": "<redacted>",
    "client": {
      "billing_address": {
        "address_id": "address_996f0fb3bb37",
        "civic_number": "1",
        "country": "Canada",
        "geocode_source": "",
        "latitude": "",
        "longitude": "",
        "postal_code": "E1E 1E1",
        "province": "NB",
        "street_name": "A St",
        "town": "Moncton"
      },
      "billing_same_as_delivery": false,
      "client_id": "clients_8d2be443ea5c",
      "client_type": "individual",
      "created_at": "2026-12-16T02:02:14.547199",
      "credit_balance": "0",
      "email": "pia.1797400934540@example.test",
      "first_name": "Pia",
      "last_name": "Preorder",
      "notes": [
        "{...}"
      ],
      "phone_number": "5065550133",
      "status": "active",
      "tenant_id": "a",
      "updated_at": "2026-12-16T02:02:14.547343"
    },
    "invoices": null,
    "items": [
      {
        "category_id": "tip",
        "discounted_subtotal": "5.00",
        "discounts": [],
        "is_taxable": false,
        "item_id": "tip",
        "name": "Tip",
        "option_id": "5",
        "option_name": "5",
        "quantity": 1,
        "subtotal": "5.00",
        "tax": "0.00",
        "taxes": [],
        "unit_price": "5.00"
      }
    ],
    "notification": {
      "error": "Email sender unavailable: no own sender and SES_SHARED_SENDER is not configured",
      "success": false
    },
    "order": {
      "access_token_hash": "<redacted>",
      "active_order_link_exp": null,
      "allow_partial_payment": false,
      "client_id": "clients_8d2be443ea5c",
      "created_at": "2026-12-16T02:02:14.570238",
      "delivery_address": null,
      "delivery_date": null,
      "delivery_method": "Pickup",
      "delivery_note": null,
      "discount_ids": [],
      "orderItems": [
        "{...}"
      ],
      "order_id": "orders_0f6532212cba",
      "order_number": "NH-261216-48484",
      "ovverride": [],
      "source": "in-store",
      "status": "Draft",
      "tenant_id": "a",
      "updated_at": "2026-12-16T02:02:14.570422"
    },
    "payments": [],
    "summary": {
      "balance_due": "5.00",
      "charge_amount": "0.00",
      "charge_type": "",
      "currency": "CAD",
      "discount_total": "0.00",
      "discounted_subtotal": "5.00",
      "non_taxable_subtotal": "5.00",
      "payment_total": "0.00",
      "pre_discount_total": "5.00",
      "tax": "0.00",
      "taxable_subtotal": "0.00",
      "taxes": [],
      "tip_amount": "5.00",
      "tip_tax": "0.00",
      "total_after_charge": "5.00",
      "total_before_charge": "5.00",
      "total_before_tip": "0.00"
    }
  },
  "message": "client and order record successfully created"
}
```

**Example error** (`400`): `POST /api/preorders/create`

Request body:

```json
{
  "order": {
    "delivery_method": "Pickup",
    "orderItems": [
      {
        "item_id": "tip",
        "option_id": "5",
        "price": 5,
        "quantity": 1
      }
    ]
  }
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "REQUIRED",
        "field": "client",
        "message": "is required"
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```


## Invoices

Invoices are created from an order (`POST /api/invoices/create`) and carry a snapshot of its lines, totals, payments and a computed `balance_due` (read-only). Statuses: `Draft`, `Pending`, `Sent`, `Paid`, `Overdue`, `Cancelled`, `Refunded`, `Credited` (an old `Issued` value still reads).

- `POST /api/invoices/<id>/resync` re-derives the invoice's lines and money from the order's current items; allowed only while the order is `Draft` and no payment exists (`409` otherwise). It never touches the status.
- `POST /api/invoices/<id>/reconcile-status` repairs an invoice whose `status` and `payment_stage` drifted from its own payments (for example after a partial failure): it recomputes each payment's stage oldest to newest, sets the invoice `Paid` only when the recomputed balance is `<= 0` and the status is not already terminal, and advances the order only forward to `Payment Received` when that just made the invoice `Paid`. It never moves an order backwards. Returns `changed: false` with no writes when nothing was out of step; safe to call repeatedly.
- With the `partial_payment` feature on, an invoice read carries a `payment_schedule` (instalments, the next amount due, the minimum deposit, and, with `payment_due_dates`, due dates and overdue amounts); `null` when off or when the order does not allow partial payment.
- Storefront reads need the order credential of the invoice's order.
- **Staff-sent mail** (MANAGER or above; the tenant admin key may; never the storefront key; `403 TENANT_READ_ONLY` while suspended). Customer mail: it counts against `limits.emails_per_day` (`429 RATE_LIMITED` with `Retry-After`), leaves from the tenant's own verified `email.sender` (a tenant without one cannot send: `502 EMAIL_SEND_FAILED`), is written in the tenant's languages (`locale.locales`, French first when both) and is not governed by any `email.send_*` switch (a deliberate staff action). Body for both: `recipient_email` (optional; default the client's email; an invalid address is `400`; a client with no email and no `recipient_email` is `400`); an unknown field is `400`. The same invoice to the same recipient within a minute is `409 DUPLICATE_SEND`; a send that fails gives its minute back, so the retry goes through. **Sending mints a fresh link, which retires the earlier one** (single-live token): tell staff that earlier payment links stop working. A failed send is an error (`502 EMAIL_SEND_FAILED`), never a silent `200`.
- `POST /api/invoices/<id>/send` emails the invoice (invoice number, lines with their customization choices, taxes, total). A `Paid` invoice reads as a receipt with its payments (non-refund, completed, oldest first) and no link. Otherwise, when the invoice is payable, has a balance and the tenant's `order_self_service_mode` is not `staff_only`, it carries a "Pay now" link to the storefront order page (`<shop>/order/<order_id>?t=<pay-scope link token>`, expiry `links.order_view_expiry_seconds`); no link for a cancelled, refunded or credited invoice. Answer `{sent_to, subject, pay_link_included, receipt}`. Audit event `invoice_emailed` (recipient domain only, `receipt` flag).
- `POST /api/invoices/<id>/send-balance-reminder` emails the amount due now, the balance after it and a pay link (`<shop>/pay-balance/<invoice_id>?amount=<cents>&exp=<unix>&plt=<pay-link token>`, expiry `links.pay_link_expiry_seconds`; it carries no console signature). Body adds `amount` (optional; default the next instalment of the invoice's `payment_schedule`, else the balance; capped at the balance; the minimum-deposit and `intent_rule` rules of a pay-link intent apply: `422`). Needs feature `partial_payment` (`403 FEATURE_DISABLED`). Refusals: `409 NO_BALANCE_DUE` (nothing left to pay), `409 PARTIAL_PAYMENT_NOT_ALLOWED` (the order is not on a plan), `409 INVOICE_NOT_PAYABLE` (cancelled, refunded or credited). Answer `{sent_to, amount, balance_after, due_context: "installment" | "final", pay_link_expires_at}`; the wording is "next instalment" or "this completes your order". Audit event `balance_reminder_sent`.

**Search.** `GET /api/invoices/list?q=` matches the invoice number, the client's name, the order's number and the order id (case-insensitive, partial).

Mounted at `/api/invoices` (`/api/v1/invoices` is the same route).

### GET `/api/invoices/<field>/<value>`

The one read route. `field` and `value` come from the URL, or are fixed by an alias; `/list` is the
alias with neither: every record, through the same filters, order and paging.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Same view also at:** `/api/invoices/id/<value>`, `/api/invoices/invoice_number/<value>`, `/api/invoices/list`, `/api/invoices/status/<value>`
- **Operation id:** `invoices.find`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `invoice_number` |
| `client_id` | exact-match filter on `client_id` |
| `order_id` | exact-match filter on `order_id` |
| `status` | exact-match filter on `status` |
| `sort` | one of `created_at`, `invoice_number`, `status` |
| `order` | `asc` (default) or `desc` |
| `from` | ISO date `YYYY-MM-DD`, inclusive: only records created on or after it (400 when not a date) |
| `to` | ISO date `YYYY-MM-DD`, inclusive: only records created on or before it (400 when not a date) |
| `exact` | `true`: an exact match on the looked-up value instead of a contains match (`1`, `true`, `yes`) |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `order_id` | any JSON |
| `discounts` | any JSON |
| `pre_discount_total` | any JSON |
| `discount_total` | any JSON |
| `tax` | any JSON |
| `total` | any JSON |
| `client_id` | any JSON |
| `status` | any JSON |
| `invoice_number` | any JSON |
| `invoice_id` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `items` | any JSON |
| `payments` | any JSON |
| `discounted_subtotal` | any JSON |
| `taxable_subtotal` | any JSON |
| `non_taxable_subtotal` | any JSON |
| `total_before_charge` | any JSON |
| `charge_type` | any JSON |
| `charge_amount` | any JSON |
| `credit_entry_id` | any JSON |
| `active_pay_link_exp` | any JSON |
| `taxes` | any JSON |
| `currency` | any JSON |
| `balance_due` | any JSON |

**Example** (`200`): `GET /api/invoices/generate/{{order_id}}`

Answer:

```json
{
  "data": {
    "balance_due": "50.00",
    "charge_amount": "0.00",
    "charge_type": "",
    "client": {
      "billing_address": {
        "address_id": "address_fc3a42622233",
        "civic_number": "1",
        "country": "Canada",
        "geocode_source": "",
        "latitude": "",
        "longitude": "",
        "postal_code": "E1E 1E1",
        "province": "NB",
        "street_name": "A St",
        "town": "B"
      },
      "billing_same_as_delivery": false,
      "client_id": "clients_e4eb44b99b57",
      "client_type": "individual",
      "created_at": "2026-12-16T02:02:08.789330",
      "credit_balance": "0",
      "email": "pat@postman.test",
      "first_name": "Pat",
      "last_name": "Postman",
      "notes": [],
      "phone_number": "5065550111",
      "status": "active",
      "tenant_id": "a",
      "updated_at": "2026-12-16T02:02:08.789343"
    },
    "created_at": "2026-12-16T02:02:08.798540",
    "currency": "CAD",
    "discount_total": "0.00",
    "discounted_subtotal": "50.00",
    "discounts": [],
    "invoice_number": null,
    "items": [
      {
        "category_id": "tip",
        "customizations": [],
        "discounted_subtotal": "50.00",
        "discounts": [],
        "is_taxable": false,
        "item_id": "tip",
        "name": "Tip",
        "option_id": "10%",
        "option_name": "10%",
        "quantity": 1,
        "subtotal": "50.00",
        "tax": "0.00",
        "taxes": [],
        "total": "50.00",
        "unit_price": "50.00"
      }
    ],
    "non_taxable_subtotal": "50.00",
    "order_id": "orders_9c5c2889af49",
    "payment_total": "0.00",
    "payments": [],
    "pre_discount_total": "50.00",
    "tax": "0.00",
    "taxable_subtotal": "0.00",
    "taxes": [],
    "tip_amount": "50.00",
    "tip_tax": "0.00",
    "total": "50.00",
    "total_before_charge": "50.00",
    "total_before_tip": "0.00",
    "updated_at": "2026-12-16T02:02:08.800979"
  },
  "message": "Invoice data generated"
}
```

**Example error** (`400`): `GET /api/invoices/status/Weird`

Answer:

```json
{
  "data": null,
  "message": "Invalid status"
}
```

### POST `/api/invoices/<invoice_id>/reconcile-status`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= SUPER_ADMIN).
- **Operation id:** `invoices.reconcile_status`

**Example** (`200`): `POST /api/invoices/{{invoice_id}}/reconcile-status`

Answer:

```json
{
  "data": {
    "changed": false,
    "invoice_id": "invoices_731457e41d52",
    "invoice_status": {
      "after": "Overdue",
      "before": "Overdue"
    },
    "order_status": {
      "after": "Draft",
      "before": "Draft"
    },
    "payments_corrected": []
  },
  "message": "Invoice reconciled"
}
```

**Example error** (`404`): `POST /api/invoices/invoices_missing/reconcile-status`

Answer:

```json
{
  "data": null,
  "message": "Invoice not found"
}
```

### POST `/api/invoices/<invoice_id>/resync`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `invoices.resync`

**Example** (`200`): `POST /api/invoices/{{invoice_id}}/resync`

Answer:

```json
{
  "data": {
    "active_pay_link_exp": null,
    "balance_due": "50.00",
    "charge_amount": "0.00",
    "charge_type": "Credit",
    "client_id": "clients_e4eb44b99b57",
    "created_at": "2026-12-16T02:02:08.798540",
    "credit_entry_id": null,
    "currency": "CAD",
    "discount_total": "0.00",
    "discounted_subtotal": "50.00",
    "discounts": [],
    "invoice_id": "invoices_731457e41d52",
    "invoice_number": "NH-261216-71192",
    "items": [
      {
        "customizations": [],
        "discounted_subtotal": "50.00",
        "discounts": [],
        "item_id": "tip",
        "name": "Tip",
        "option_id": "10%",
        "option_name": "10%",
        "quantity": "1",
        "subtotal": "50.00",
        "tax": "0.00",
        "taxes": [],
        "total": "50.00",
        "unit_price": "50.00"
      }
    ],
    "non_taxable_subtotal": "50.00",
    "order_id": "orders_9c5c2889af49",
    "payments": [],
    "pre_discount_total": "50.00",
    "status": "Overdue",
    "tax": "0.00",
    "taxable_subtotal": "0.00",
    "taxes": [],
    "tenant_id": "a",
    "total": "50.00",
    "total_before_charge": "50.00",
    "updated_at": "2026-12-16T02:02:09.644574"
  },
  "message": "Invoice resynced successfully"
}
```

### POST `/api/invoices/<invoice_id>/send`

Email the invoice (a receipt once it is Paid) with a fresh Pay-now link when it can still be paid.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `invoices.send`

**Body (`SendInvoiceBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `recipient_email` | email | no |  | max 254 chars |

### POST `/api/invoices/<invoice_id>/send-balance-reminder`

Email a balance reminder: the amount due now, the balance after it, a pay link.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `invoices.send_balance_reminder`

### POST `/api/invoices/create`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER); storefront key.
- **Operation id:** `invoices.create`

**Body (`CreateInvoice`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `order_id` | string | yes |  | max 64 chars; not blank |
| `charge_type` | string | no |  | max 60 chars; null allowed |
| `charge_amount` | decimal (number or string) | no |  | min 0; null allowed |
| `payment_type` | string | no |  | max 60 chars; null allowed |

**Example** (`200`): `POST /api/invoices/create`

Request body:

```json
{
  "charge_amount": 2.5,
  "charge_type": "Credit Card",
  "order_id": "orders_9c5c2889af49",
  "payment_type": "Credit Card"
}
```

Answer:

```json
{
  "data": {
    "active_pay_link_exp": null,
    "balance_due": "50.00",
    "charge_amount": "0.00",
    "charge_type": "Credit Card",
    "client_id": "clients_e4eb44b99b57",
    "created_at": "2026-12-16T02:02:08.798540",
    "credit_entry_id": null,
    "currency": "CAD",
    "discount_total": "0.00",
    "discounted_subtotal": "50.00",
    "discounts": [],
    "invoice_id": "invoices_731457e41d52",
    "invoice_number": "NH-261216-71192",
    "items": [
      {
        "customizations": [],
        "discounted_subtotal": "50.00",
        "discounts": [],
        "item_id": "tip",
        "name": "Tip",
        "option_id": "10%",
        "option_name": "10%",
        "quantity": "1",
        "subtotal": "50.00",
        "tax": "0.00",
        "taxes": [],
        "total": "50.00",
        "unit_price": "50.00"
      }
    ],
    "non_taxable_subtotal": "50.00",
    "order_id": "orders_9c5c2889af49",
    "payments": [],
    "pre_discount_total": "50.00",
    "status": "Draft",
    "tax": "0.00",
    "taxable_subtotal": "0.00",
    "taxes": [],
    "tenant_id": "a",
    "total": "50.00",
    "total_before_charge": "50.00",
    "updated_at": "2026-12-16T02:02:08.882597"
  },
  "message": "Invoice created"
}
```

**Example error** (`400`): `POST /api/invoices/create`

Request body:

```json
{}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "REQUIRED",
        "field": "order_id",
        "message": "is required"
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### DELETE `/api/invoices/delete/<invoice_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `invoices.delete`

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `order_id` | any JSON |
| `discounts` | any JSON |
| `pre_discount_total` | any JSON |
| `discount_total` | any JSON |
| `tax` | any JSON |
| `total` | any JSON |
| `client_id` | any JSON |
| `status` | any JSON |
| `invoice_number` | any JSON |
| `invoice_id` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `items` | any JSON |
| `payments` | any JSON |
| `discounted_subtotal` | any JSON |
| `taxable_subtotal` | any JSON |
| `non_taxable_subtotal` | any JSON |
| `total_before_charge` | any JSON |
| `charge_type` | any JSON |
| `charge_amount` | any JSON |
| `credit_entry_id` | any JSON |
| `active_pay_link_exp` | any JSON |
| `taxes` | any JSON |
| `currency` | any JSON |
| `balance_due` | any JSON |

**Example** (`200`): `DELETE /api/invoices/delete/{{second_invoice_id}}`

Answer:

```json
{
  "data": {
    "active_pay_link_exp": null,
    "balance_due": "50.00",
    "charge_amount": "0.00",
    "charge_type": "ignored",
    "client_id": "clients_e4eb44b99b57",
    "created_at": "2026-12-16T02:02:08.798540",
    "credit_entry_id": null,
    "currency": "CAD",
    "discount_total": "0.00",
    "discounted_subtotal": "50.00",
    "discounts": [],
    "invoice_id": "invoices_08b32ac4ff7d",
    "invoice_number": "NH-261216-33005",
    "items": [
      {
        "customizations": [],
        "discounted_subtotal": "50.00",
        "discounts": [],
        "item_id": "tip",
        "name": "Tip",
        "option_id": "10%",
        "option_name": "10%",
        "quantity": "1",
        "subtotal": "50.00",
        "tax": "0.00",
        "taxes": [],
        "total": "50.00",
        "unit_price": "50.00"
      }
    ],
    "non_taxable_subtotal": "50.00",
    "order_id": "orders_9c5c2889af49",
    "payments": [],
    "pre_discount_total": "50.00",
    "status": "Cancelled",
    "tax": "0.00",
    "taxable_subtotal": "0.00",
    "taxes": [],
    "total": "50.00",
    "total_before_charge": "50.00",
    "updated_at": "2026-12-16T02:02:09.878033"
  },
  "message": "Invoice deleted successfully"
}
```

### GET `/api/invoices/generate/<order_id>`

The invoice data an order would produce, not saved.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `invoices.generate`

**Example** (`200`): `GET /api/invoices/generate/{{order_id}}`

Answer:

```json
{
  "data": {
    "balance_due": "50.00",
    "charge_amount": "0.00",
    "charge_type": "",
    "client": {
      "billing_address": {
        "address_id": "address_fc3a42622233",
        "civic_number": "1",
        "country": "Canada",
        "geocode_source": "",
        "latitude": "",
        "longitude": "",
        "postal_code": "E1E 1E1",
        "province": "NB",
        "street_name": "A St",
        "town": "B"
      },
      "billing_same_as_delivery": false,
      "client_id": "clients_e4eb44b99b57",
      "client_type": "individual",
      "created_at": "2026-12-16T02:02:08.789330",
      "credit_balance": "0",
      "email": "pat@postman.test",
      "first_name": "Pat",
      "last_name": "Postman",
      "notes": [],
      "phone_number": "5065550111",
      "status": "active",
      "tenant_id": "a",
      "updated_at": "2026-12-16T02:02:08.789343"
    },
    "created_at": "2026-12-16T02:02:08.798540",
    "currency": "CAD",
    "discount_total": "0.00",
    "discounted_subtotal": "50.00",
    "discounts": [],
    "invoice_number": null,
    "items": [
      {
        "category_id": "tip",
        "customizations": [],
        "discounted_subtotal": "50.00",
        "discounts": [],
        "is_taxable": false,
        "item_id": "tip",
        "name": "Tip",
        "option_id": "10%",
        "option_name": "10%",
        "quantity": 1,
        "subtotal": "50.00",
        "tax": "0.00",
        "taxes": [],
        "total": "50.00",
        "unit_price": "50.00"
      }
    ],
    "non_taxable_subtotal": "50.00",
    "order_id": "orders_9c5c2889af49",
    "payment_total": "0.00",
    "payments": [],
    "pre_discount_total": "50.00",
    "tax": "0.00",
    "taxable_subtotal": "0.00",
    "taxes": [],
    "tip_amount": "50.00",
    "tip_tax": "0.00",
    "total": "50.00",
    "total_before_charge": "50.00",
    "total_before_tip": "0.00",
    "updated_at": "2026-12-16T02:02:08.800979"
  },
  "message": "Invoice data generated"
}
```

### GET `/api/invoices/order/<order_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `invoices.by_order`

**Example** (`200`): `GET /api/invoices/order/{{order_id}}`

Answer:

```json
{
  "data": [
    {
      "active_pay_link_exp": null,
      "balance_due": "50.00",
      "charge_amount": "0.00",
      "charge_type": "ignored",
      "client_id": "clients_e4eb44b99b57",
      "created_at": "2026-12-16T02:02:08.798540",
      "credit_entry_id": null,
      "currency": "CAD",
      "discount_total": "0.00",
      "discounted_subtotal": "50.00",
      "discounts": [],
      "invoice_id": "invoices_08b32ac4ff7d",
      "invoice_number": "NH-261216-33005",
      "items": [
        "{...}"
      ],
      "non_taxable_subtotal": "50.00",
      "order_id": "orders_9c5c2889af49",
      "payment_schedule": {
        "balance_due": "50.00",
        "instalments": [
          "{...}",
          "..."
        ],
        "minimum_deposit": "15.00",
        "next": "{...}",
        "overdue": false,
        "overdue_amount": "0.00",
        "paid": "0.00",
        "paid_percent": "0.00",
        "prep_gate": "{...}",
        "total": "50.00"
      },
      "payments": [],
      "pre_discount_total": "50.00",
      "status": "Draft",
      "tax": "0.00",
      "taxable_subtotal": "0.00",
      "taxes": [],
      "tenant_id": "a",
      "total": "50.00",
      "total_before_charge": "50.00",
      "updated_at": "2026-12-16T02:02:08.939811"
    },
    "..."
  ],
  "message": "invoice record retrieved successfully"
}
```

### DELETE `/api/invoices/purge/<invoice_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `invoices.purge`

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `order_id` | any JSON |
| `discounts` | any JSON |
| `pre_discount_total` | any JSON |
| `discount_total` | any JSON |
| `tax` | any JSON |
| `total` | any JSON |
| `client_id` | any JSON |
| `status` | any JSON |
| `invoice_number` | any JSON |
| `invoice_id` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `items` | any JSON |
| `payments` | any JSON |
| `discounted_subtotal` | any JSON |
| `taxable_subtotal` | any JSON |
| `non_taxable_subtotal` | any JSON |
| `total_before_charge` | any JSON |
| `charge_type` | any JSON |
| `charge_amount` | any JSON |
| `credit_entry_id` | any JSON |
| `active_pay_link_exp` | any JSON |
| `taxes` | any JSON |
| `currency` | any JSON |
| `balance_due` | any JSON |

**Example** (`200`): `DELETE /api/invoices/purge/{{second_invoice_id}}`

Answer:

```json
{
  "data": {
    "active_pay_link_exp": null,
    "balance_due": "50.00",
    "charge_amount": "0.00",
    "charge_type": "ignored",
    "client_id": "clients_e4eb44b99b57",
    "created_at": "2026-12-16T02:02:08.798540",
    "credit_entry_id": null,
    "currency": "CAD",
    "discount_total": "0.00",
    "discounted_subtotal": "50.00",
    "discounts": [],
    "invoice_id": "invoices_08b32ac4ff7d",
    "invoice_number": "NH-261216-33005",
    "items": [
      {
        "customizations": [],
        "discounted_subtotal": "50.00",
        "discounts": [],
        "item_id": "tip",
        "name": "Tip",
        "option_id": "10%",
        "option_name": "10%",
        "quantity": "1",
        "subtotal": "50.00",
        "tax": "0.00",
        "taxes": [],
        "total": "50.00",
        "unit_price": "50.00"
      }
    ],
    "non_taxable_subtotal": "50.00",
    "order_id": "orders_9c5c2889af49",
    "payments": [],
    "pre_discount_total": "50.00",
    "status": "Cancelled",
    "tax": "0.00",
    "taxable_subtotal": "0.00",
    "taxes": [],
    "total": "50.00",
    "total_before_charge": "50.00",
    "updated_at": "2026-12-16T02:02:09.878033"
  },
  "message": "Invoice purged"
}
```

**Example error** (`403`): `DELETE /api/invoices/purge/{{invoice_id}}`

Answer:

```json
{
  "data": null,
  "error_code": "ROLE_FORBIDDEN",
  "message": "Forbidden"
}
```

### POST `/api/invoices/update/<invoice_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `invoices.update`

**Body (partial: send only what changes)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `invoice_id` | string | no |  |  |
| `charge_type` | string | no |  | max 60 chars; null allowed |
| `charge_amount` | decimal (number or string) | no |  | min 0; null allowed |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `order_id` | any JSON |
| `discounts` | any JSON |
| `pre_discount_total` | any JSON |
| `discount_total` | any JSON |
| `tax` | any JSON |
| `total` | any JSON |
| `client_id` | any JSON |
| `status` | any JSON |
| `invoice_number` | any JSON |
| `invoice_id` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `items` | any JSON |
| `payments` | any JSON |
| `discounted_subtotal` | any JSON |
| `taxable_subtotal` | any JSON |
| `non_taxable_subtotal` | any JSON |
| `total_before_charge` | any JSON |
| `charge_type` | any JSON |
| `charge_amount` | any JSON |
| `credit_entry_id` | any JSON |
| `active_pay_link_exp` | any JSON |
| `taxes` | any JSON |
| `currency` | any JSON |
| `balance_due` | any JSON |

**Example** (`200`): `POST /api/invoices/update/{{invoice_id}}`

Request body:

```json
{
  "charge_type": "Credit"
}
```

Answer:

```json
{
  "data": {
    "active_pay_link_exp": null,
    "balance_due": "50.00",
    "charge_amount": "0.00",
    "charge_type": "Credit",
    "client_id": "clients_e4eb44b99b57",
    "created_at": "2026-12-16T02:02:08.798540",
    "credit_entry_id": null,
    "currency": "CAD",
    "discount_total": "0.00",
    "discounted_subtotal": "50.00",
    "discounts": [],
    "invoice_id": "invoices_731457e41d52",
    "invoice_number": "NH-261216-71192",
    "items": [
      {
        "customizations": [],
        "discounted_subtotal": "50.00",
        "discounts": [],
        "item_id": "tip",
        "name": "Tip",
        "option_id": "10%",
        "option_name": "10%",
        "quantity": "1",
        "subtotal": "50.00",
        "tax": "0.00",
        "taxes": [],
        "total": "50.00",
        "unit_price": "50.00"
      }
    ],
    "non_taxable_subtotal": "50.00",
    "order_id": "orders_9c5c2889af49",
    "payments": [],
    "pre_discount_total": "50.00",
    "status": "Draft",
    "tax": "0.00",
    "taxable_subtotal": "0.00",
    "taxes": [],
    "total": "50.00",
    "total_before_charge": "50.00",
    "updated_at": "2026-12-16T02:02:09.424188"
  },
  "message": "Invoice updated successfully"
}
```

### PUT `/api/invoices/update/<invoice_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `invoices.update`

**Body (partial: send only what changes)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `invoice_id` | string | no |  |  |
| `charge_type` | string | no |  | max 60 chars; null allowed |
| `charge_amount` | decimal (number or string) | no |  | min 0; null allowed |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `order_id` | any JSON |
| `discounts` | any JSON |
| `pre_discount_total` | any JSON |
| `discount_total` | any JSON |
| `tax` | any JSON |
| `total` | any JSON |
| `client_id` | any JSON |
| `status` | any JSON |
| `invoice_number` | any JSON |
| `invoice_id` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `items` | any JSON |
| `payments` | any JSON |
| `discounted_subtotal` | any JSON |
| `taxable_subtotal` | any JSON |
| `non_taxable_subtotal` | any JSON |
| `total_before_charge` | any JSON |
| `charge_type` | any JSON |
| `charge_amount` | any JSON |
| `credit_entry_id` | any JSON |
| `active_pay_link_exp` | any JSON |
| `taxes` | any JSON |
| `currency` | any JSON |
| `balance_due` | any JSON |

**Example** (`200`): `PUT /api/invoices/update/{{invoice_id}}`

Request body:

```json
{
  "charge_amount": "1.25",
  "charge_type": "Debit"
}
```

Answer:

```json
{
  "data": {
    "active_pay_link_exp": null,
    "balance_due": "50.00",
    "charge_amount": "0.00",
    "charge_type": "Debit",
    "client_id": "clients_e4eb44b99b57",
    "created_at": "2026-12-16T02:02:08.798540",
    "credit_entry_id": null,
    "currency": "CAD",
    "discount_total": "0.00",
    "discounted_subtotal": "50.00",
    "discounts": [],
    "invoice_id": "invoices_731457e41d52",
    "invoice_number": "NH-261216-71192",
    "items": [
      {
        "customizations": [],
        "discounted_subtotal": "50.00",
        "discounts": [],
        "item_id": "tip",
        "name": "Tip",
        "option_id": "10%",
        "option_name": "10%",
        "quantity": "1",
        "subtotal": "50.00",
        "tax": "0.00",
        "taxes": [],
        "total": "50.00",
        "unit_price": "50.00"
      }
    ],
    "non_taxable_subtotal": "50.00",
    "order_id": "orders_9c5c2889af49",
    "payments": [],
    "pre_discount_total": "50.00",
    "status": "Draft",
    "tax": "0.00",
    "taxable_subtotal": "0.00",
    "taxes": [],
    "total": "50.00",
    "total_before_charge": "50.00",
    "updated_at": "2026-12-16T02:02:09.380651"
  },
  "message": "Invoice updated successfully"
}
```

**Example error** (`400`): `PUT /api/invoices/update/{{invoice_id}}`

Request body:

```json
{
  "total": 1
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "UNKNOWN_FIELD",
        "field": "total",
        "message": "is not a field of this resource"
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### POST `/api/invoices/update/<invoice_id>/status/<status>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `invoices.set_status`

**Example** (`200`): `POST /api/invoices/update/{{invoice_id}}/status/Pending`

Answer:

```json
{
  "data": {
    "active_pay_link_exp": null,
    "balance_due": "50.00",
    "charge_amount": "0.00",
    "charge_type": "Credit",
    "client_id": "clients_e4eb44b99b57",
    "created_at": "2026-12-16T02:02:08.798540",
    "credit_entry_id": null,
    "currency": "CAD",
    "discount_total": "0.00",
    "discounted_subtotal": "50.00",
    "discounts": [],
    "invoice_id": "invoices_731457e41d52",
    "invoice_number": "NH-261216-71192",
    "items": [
      {
        "customizations": [],
        "discounted_subtotal": "50.00",
        "discounts": [],
        "item_id": "tip",
        "name": "Tip",
        "option_id": "10%",
        "option_name": "10%",
        "quantity": "1",
        "subtotal": "50.00",
        "tax": "0.00",
        "taxes": [],
        "total": "50.00",
        "unit_price": "50.00"
      }
    ],
    "non_taxable_subtotal": "50.00",
    "order_id": "orders_9c5c2889af49",
    "payments": [],
    "pre_discount_total": "50.00",
    "status": "Pending",
    "tax": "0.00",
    "taxable_subtotal": "0.00",
    "taxes": [],
    "tenant_id": "a",
    "total": "50.00",
    "total_before_charge": "50.00",
    "updated_at": "2026-12-16T02:02:09.522447"
  },
  "message": "Invoice status updated"
}
```

### PUT `/api/invoices/update/<invoice_id>/status/<status>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `invoices.set_status`

**Example** (`200`): `PUT /api/invoices/update/{{invoice_id}}/status/Sent`

Answer:

```json
{
  "data": {
    "active_pay_link_exp": null,
    "balance_due": "50.00",
    "charge_amount": "0.00",
    "charge_type": "Credit",
    "client_id": "clients_e4eb44b99b57",
    "created_at": "2026-12-16T02:02:08.798540",
    "credit_entry_id": null,
    "currency": "CAD",
    "discount_total": "0.00",
    "discounted_subtotal": "50.00",
    "discounts": [],
    "invoice_id": "invoices_731457e41d52",
    "invoice_number": "NH-261216-71192",
    "items": [
      {
        "customizations": [],
        "discounted_subtotal": "50.00",
        "discounts": [],
        "item_id": "tip",
        "name": "Tip",
        "option_id": "10%",
        "option_name": "10%",
        "quantity": "1",
        "subtotal": "50.00",
        "tax": "0.00",
        "taxes": [],
        "total": "50.00",
        "unit_price": "50.00"
      }
    ],
    "non_taxable_subtotal": "50.00",
    "order_id": "orders_9c5c2889af49",
    "payments": [],
    "pre_discount_total": "50.00",
    "status": "Sent",
    "tax": "0.00",
    "taxable_subtotal": "0.00",
    "taxes": [],
    "tenant_id": "a",
    "total": "50.00",
    "total_before_charge": "50.00",
    "updated_at": "2026-12-16T02:02:09.481870"
  },
  "message": "Invoice status updated"
}
```

**Example error** (`400`): `PUT /api/invoices/update/{{invoice_id}}/status/Banana`

Answer:

```json
{
  "data": null,
  "message": "Invalid status 'Banana'. Valid values: Cancelled, Credited, Draft, Overdue, Paid, Pending, Refund..."
}
```

### POST `/api/invoices/update/status/<invoice_id>`

Deprecated: the status in the body. Use /update/<id>/status/<status>.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `invoices.set_status_body`

**Body (`StatusBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `status` | string (enum) | yes |  | one of `Cancelled`, `Credited`, `Draft`, `Overdue`, `Paid`, `Pending`, `Refunded`, `Sent` |

### PUT `/api/invoices/update/status/<invoice_id>`

Deprecated: the status in the body. Use /update/<id>/status/<status>.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `invoices.set_status_body`

**Body (`StatusBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `status` | string (enum) | yes |  | one of `Cancelled`, `Credited`, `Draft`, `Overdue`, `Paid`, `Pending`, `Refunded`, `Sent` |

**Example** (`200`): `PUT /api/invoices/update/status/{{invoice_id}}`

Request body:

```json
{
  "status": "Overdue"
}
```

Answer:

```json
{
  "data": {
    "active_pay_link_exp": null,
    "balance_due": "50.00",
    "charge_amount": "0.00",
    "charge_type": "Credit",
    "client_id": "clients_e4eb44b99b57",
    "created_at": "2026-12-16T02:02:08.798540",
    "credit_entry_id": null,
    "currency": "CAD",
    "discount_total": "0.00",
    "discounted_subtotal": "50.00",
    "discounts": [],
    "invoice_id": "invoices_731457e41d52",
    "invoice_number": "NH-261216-71192",
    "items": [
      {
        "customizations": [],
        "discounted_subtotal": "50.00",
        "discounts": [],
        "item_id": "tip",
        "name": "Tip",
        "option_id": "10%",
        "option_name": "10%",
        "quantity": "1",
        "subtotal": "50.00",
        "tax": "0.00",
        "taxes": [],
        "total": "50.00",
        "unit_price": "50.00"
      }
    ],
    "non_taxable_subtotal": "50.00",
    "order_id": "orders_9c5c2889af49",
    "payments": [],
    "pre_discount_total": "50.00",
    "status": "Overdue",
    "tax": "0.00",
    "taxable_subtotal": "0.00",
    "taxes": [],
    "tenant_id": "a",
    "total": "50.00",
    "total_before_charge": "50.00",
    "updated_at": "2026-12-16T02:02:09.557745"
  },
  "message": "Invoice status updated"
}
```


## Payments

**Recording a payment (`POST /api/payments/create`).** The route resolves the order and invoice, then the server decides the outcome: it computes the payment stage (`Full`, `Partial`), moves the invoice (`Paid` or `Pending`) and the order (`Payment Received` or `Deposit Received`) and rejects money for a dead order (`Canceled`) or invoice (`Cancelled`, `Refunded`, `Credited`) with `409`. `payment_stage` in the body is never trusted. The gateway's `amount` is stored as `total`. Allowed values: `payment_type` `Credit Card`, `Debit Card`, `Square (in-person card)`, `Cash`, `E-Transfer`, `ACH`; `payment_source` `Helcim`, `Square`, `Cash`, `E-Transfer`, `Internal`; `payment_method` `Online`, `Offline`; `status` `Pending`, `Completed`, `Failed`, `Refunded`, `Canceled`.

**Duplicate gateway transactions.** A `Completed`, non-refund payment from `Helcim` or `Square` with a `transaction_number` is claimed atomically: a second payment with the same number is `409` with `error_code` `duplicate_transaction` (and the existing `payment_id` when it belongs to the same order). Store credit, cash and e-transfer are not claimed. `transaction_idempotency_key` (25 to 36 letters, digits, `-` or `_`; the server generates one when omitted) is stored on the payment as the caller's own reference.

**Payments flagged for review.** A payment that did not match its payment intent (pay-link flow) is recorded with `needs_review: true`. `GET /api/payments/review` lists them; `POST /api/payments/review/<payment_id>/resolve` `{note}` clears the flag with a note of what staff did (`409` when it was not waiting).

**Emails.** On success the business and the customer are emailed (receipt); a failure to send never fails or rolls back the payment.

**Storefront.** Needs `X-Order-Token`. With a derived order-view token (scope `pay`) only `Helcim` or `Square` payments are accepted and `payment_method` is forced to `Online`.

**Refunds.** Two routes: `DELETE /api/payments/refund/<payment_id>` (gateway-agnostic record; the answer names the `payment_source` so the caller knows which system performs the reversal) and `POST /api/payments/refund/manual/<payment_id>` `{payment_source, reason, manual_ref}` for `Cash`, `Square`, `E-Transfer`, `Internal` (no gateway call; `400` for `Helcim`). Both: the order must be in a refundable status (`Deposit Received`, `Payment Received`, `Delivered`, `Completed`), a payment already `Refunded` is refused, the refund amount is the invoice's amount before the non-refundable charge, a negative refund payment is recorded, then the original payment becomes `Refunded`, the invoice `Refunded` and the order `Canceled` in one transaction. The manual route also needs the payment `Completed` and answers `409` for an invoice or order already in a terminal state.

Mounted at `/api/payments` (`/api/v1/payments` is the same route).

### GET `/api/payments/<field>/<value>`

The one read route. `field` and `value` come from the URL, or are fixed by an alias; `/list` is the
alias with neither: every record, through the same filters, order and paging.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Same view also at:** `/api/payments/id/<value>`, `/api/payments/invoice/<value>`, `/api/payments/invoice_id/<value>`, `/api/payments/list`, `/api/payments/status/<value>`, `/api/payments/transaction_number/<value>`
- **Operation id:** `payments.find`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `transaction_number`, `payment_id`, `order_id`, `invoice_id` |
| `order_id` | exact-match filter on `order_id` |
| `invoice_id` | exact-match filter on `invoice_id` |
| `client_id` | exact-match filter on `client_id` |
| `status` | exact-match filter on `status` |
| `payment_type` | exact-match filter on `payment_type` |
| `payment_source` | exact-match filter on `payment_source` |
| `payment_stage` | exact-match filter on `payment_stage` |
| `sort` | one of `created_at`, `payment_datetime`, `status`, `total` |
| `order` | `asc` (default) or `desc` |
| `exact` | `true`: an exact match on the looked-up value instead of a contains match (`1`, `true`, `yes`) |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `order_id` | any JSON |
| `payment_type` | any JSON |
| `transaction_number` | any JSON |
| `payment_datetime` | any JSON |
| `sub_total` | any JSON |
| `discount` | any JSON |
| `charge_type` | any JSON |
| `charge_amount` | any JSON |
| `total` | any JSON |
| `tax` | any JSON |
| `status` | any JSON |
| `payment_stage` | any JSON |
| `payment_source` | any JSON |
| `invoice_id` | any JSON |
| `payment_id` | any JSON |
| `parent_payment_id` | any JSON |
| `notes` | any JSON |
| `client_id` | any JSON |
| `transaction_ip` | any JSON |
| `transaction_idempotency_key` | any JSON |
| `transaction_gateway_detail` | any JSON |
| `needs_review` | any JSON |
| `review_reason` | any JSON |
| `review_note` | any JSON |
| `reviewed_at` | any JSON |
| `intent_id` | any JSON |
| `payment_method` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |

**Example** (`200`): `GET /api/payments/id/{{payment_id}}`

Answer:

```json
{
  "data": {
    "charge_amount": "0.00",
    "charge_type": null,
    "client_id": null,
    "created_at": "2026-12-16T02:02:11.234183",
    "discount": "0.00",
    "intent_id": null,
    "invoice_id": "invoices_fffe2705afdb",
    "needs_review": false,
    "notes": "deposit",
    "order_id": "orders_9593376441bb",
    "parent_payment_id": null,
    "payment_datetime": "2026-12-16T02:02:11.234167",
    "payment_id": "payments_8267302e1b2a",
    "payment_method": null,
    "payment_source": "Cash",
    "payment_stage": "Partial",
    "payment_type": "Cash",
    "review_note": null,
    "review_reason": null,
    "reviewed_at": null,
    "status": "Completed",
    "sub_total": "0.00",
    "tax": "0.00",
    "total": "20",
    "transaction_gateway_detail": null,
    "transaction_idempotency_key": "<redacted>",
    "transaction_ip": null,
    "transaction_number": null,
    "updated_at": "2026-12-16T02:02:11.234598"
  },
  "message": "Payment retrieved"
}
```

**Example error** (`400`): `GET /api/payments/status/Weird`

Answer:

```json
{
  "data": null,
  "message": "Invalid status"
}
```

### PUT `/api/payments/cancel/<payment_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `payments.cancel`

**Example error** (`409`): `PUT /api/payments/cancel/{{payment_id}}`

Answer:

```json
{
  "data": null,
  "message": "Only a Pending payment can be marked Canceled (this one is 'Completed')"
}
```

### POST `/api/payments/create`

Record a payment against an invoice (partial when the order allows it); the stage is worked out here.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER); storefront key.
- **Operation id:** `payments.create`

**Body (`CreatePayment`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `order_id` | string | yes |  | max 64 chars; not blank |
| `invoice_id` | string | yes |  | max 64 chars; not blank |
| `amount` | decimal (number or string) | no |  | min 0 |
| `total` | decimal (number or string) | no |  | min 0 |
| `sub_total` | decimal (number or string) | no |  | null allowed |
| `tax` | decimal (number or string) | no |  | null allowed |
| `discount` | decimal (number or string) | no |  | null allowed |
| `charge_amount` | decimal (number or string) | no |  | min 0; null allowed |
| `charge_type` | string | no |  | max 60 chars; null allowed |
| `payment_type` | string (enum) | no |  | one of `Credit Card`, `Debit Card`, `Square (in-person card)`, `Cash`, `E-Transfer`, `ACH`; null allowed |
| `payment_source` | string (enum) | no |  | one of `Helcim`, `Square`, `Cash`, `E-Transfer`, `Internal`; null allowed |
| `payment_method` | string (enum) | no |  | one of `Online`, `Offline`; null allowed |
| `payment_stage` | string | no |  | max 20 chars; null allowed |
| `status` | string (enum) | no |  | one of `Pending`, `Completed`, `Failed`, `Refunded`, `Canceled`; null allowed |
| `transaction_number` | string | no |  | max 120 chars; null allowed |
| `transaction_ip` | string | no |  | max 64 chars; null allowed |
| `transaction_idempotency_key` | string | no |  | max 64 chars; null allowed |
| `payment_datetime` | string | no |  | max 40 chars; null allowed |
| `notes` | string | no |  | max 2000 chars; null allowed |
| `client_id` | string | no |  | max 64 chars; null allowed |
| `transaction_gateway_detail` | any JSON | no |  | null allowed |

**Example** (`201`): `POST /api/payments/create`

Request body:

```json
{
  "amount": 20,
  "invoice_id": "invoices_fffe2705afdb",
  "notes": "deposit",
  "order_id": "orders_9593376441bb",
  "payment_source": "Cash",
  "payment_type": "Cash"
}
```

Answer:

```json
{
  "data": {
    "charge_amount": "0.00",
    "charge_type": null,
    "client_id": null,
    "created_at": "2026-12-16T02:02:11.234183",
    "discount": "0.00",
    "intent_id": null,
    "invoice_id": "invoices_fffe2705afdb",
    "needs_review": false,
    "notes": "deposit",
    "order_id": "orders_9593376441bb",
    "parent_payment_id": null,
    "payment_datetime": "2026-12-16T02:02:11.234167",
    "payment_id": "payments_8267302e1b2a",
    "payment_method": null,
    "payment_source": "Cash",
    "payment_stage": "Partial",
    "payment_type": "Cash",
    "review_note": null,
    "review_reason": null,
    "reviewed_at": null,
    "status": "Completed",
    "sub_total": "0.00",
    "tax": "0.00",
    "total": "20",
    "transaction_gateway_detail": null,
    "transaction_idempotency_key": "<redacted>",
    "transaction_ip": null,
    "transaction_number": null,
    "updated_at": "2026-12-16T02:02:11.234598"
  },
  "message": "payment record create successfully"
}
```

**Example error** (`409`): `POST /api/payments/create`

Request body:

```json
{
  "amount": 5,
  "invoice_id": "invoices_fffe2705afdb",
  "order_id": "orders_9593376441bb",
  "payment_source": "Helcim",
  "payment_type": "Credit Card",
  "transaction_number": "PM-1797400931325"
}
```

Answer:

```json
{
  "code": "duplicate_transaction",
  "data": null,
  "message": "A payment with this transaction number already exists",
  "payment_id": "payments_1186b427d2cc"
}
```

### PUT `/api/payments/failed/<payment_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `payments.fail`

**Example error** (`409`): `PUT /api/payments/failed/{{payment_id}}`

Answer:

```json
{
  "data": null,
  "message": "Only a Pending payment can be marked Failed (this one is 'Completed')"
}
```

### GET `/api/payments/order/<order_id>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER); storefront key.
- **Operation id:** `payments.by_order`

**Example** (`200`): `GET /api/payments/order/{{order_id}}`

Answer:

```json
{
  "data": [
    {
      "charge_amount": "0.15",
      "charge_type": "Credit Card",
      "client_id": null,
      "created_at": "2026-12-16T02:02:11.361612",
      "discount": "0.00",
      "intent_id": null,
      "invoice_id": "invoices_fffe2705afdb",
      "needs_review": false,
      "notes": null,
      "order_id": "orders_9593376441bb",
      "parent_payment_id": null,
      "payment_datetime": "2026-12-16T02:02:11.361598",
      "payment_id": "payments_1186b427d2cc",
      "payment_method": "Online",
      "payment_source": "Helcim",
      "payment_stage": "Partial",
      "payment_type": "Credit Card",
      "review_note": null,
      "review_reason": null,
      "reviewed_at": null,
      "status": "Completed",
      "sub_total": "0.00",
      "tax": "0.00",
      "total": "5",
      "transaction_gateway_detail": null,
      "transaction_idempotency_key": "<redacted>",
      "transaction_ip": null,
      "transaction_number": "PM-1797400931325",
      "updated_at": "2026-12-16T02:02:11.362124"
    },
    "..."
  ],
  "message": "payment record retrieved successfully"
}
```

**Example error** (`403`): `GET /api/payments/order/{{order_id}}`

Answer:

```json
{
  "data": null,
  "message": "Unauthorized"
}
```

### POST `/api/payments/redeem-credit`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `payments.redeem_credit`

**Example error** (`403`): `POST /api/payments/redeem-credit`

Request body:

```json
{
  "amount": 5,
  "client_id": "clients_dceff1ac97ba",
  "invoice_id": "invoices_fffe2705afdb",
  "order_id": "orders_9593376441bb"
}
```

Answer:

```json
{
  "data": null,
  "error_code": "FEATURE_DISABLED",
  "message": "The store credit feature is not enabled for this workspace"
}
```

### DELETE `/api/payments/refund/<payment_id>`

Refund a payment in full (any source); the answer's payment_source tells the caller where to reverse it.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `payments.refund`

**Example** (`201`): `DELETE /api/payments/refund/{{refund_payment_id}}`

Request body:

```json
{
  "reason": "customer return"
}
```

Answer:

```json
{
  "data": {
    "charge_amount_retained": "0",
    "invoice_status": "Refunded",
    "order_status": "Canceled",
    "payment_source": "Cash",
    "refund_amount": "50.00",
    "refund_payment": {
      "charge_amount": "0.00",
      "charge_type": null,
      "client_id": null,
      "created_at": "2026-12-16T02:02:12.368461",
      "discount": "0.00",
      "intent_id": null,
      "invoice_id": "invoices_c112a2211998",
      "needs_review": false,
      "notes": "Refund for payment payments_1b7961d74bc5. Reason: customer return",
      "order_id": "orders_fe826c89c406",
      "parent_payment_id": "payments_1b7961d74bc5",
      "payment_datetime": "2026-12-16T02:02:12.368375",
      "payment_id": "payments_f6b85c2e7bc3",
      "payment_method": null,
      "payment_source": "Cash",
      "payment_stage": "Refund",
      "payment_type": "Cash",
      "review_note": null,
      "review_reason": null,
      "reviewed_at": null,
      "status": "Refunded",
      "sub_total": "0.00",
      "tax": "0.00",
      "total": "-50.00",
      "transaction_gateway_detail": null,
      "transaction_idempotency_key": "<redacted>",
      "transaction_ip": null,
      "transaction_number": "REFUND-payments_1b7961d74bc5",
      "updated_at": "2026-12-16T02:02:12.369342"
    }
  },
  "message": "Refund processed successfully"
}
```

**Example error** (`400`): `DELETE /api/payments/refund/{{refund_payment_id}}`

Answer:

```json
{
  "data": null,
  "message": "This payment has already been refunded"
}
```

### POST `/api/payments/refund/manual/<payment_id>`

Record a refund for a Cash / Square / E-Transfer / Internal payment: no gateway call, staff reverse it offline.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `payments.refund_manual`

**Body (`ManualRefund`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `payment_source` | string (enum) | yes |  | one of `Square`, `Cash`, `E-Transfer`, `Internal` |
| `reason` | string | no |  | max 500 chars; null allowed |
| `manual_ref` | string | no |  | max 120 chars; null allowed |

**Example** (`200`): `POST /api/payments/refund/manual/{{payment_id}}`

Request body:

```json
{
  "manual_ref": "cash-001",
  "payment_source": "Cash",
  "reason": "order error"
}
```

Answer:

```json
{
  "data": {
    "invoice_status": "Refunded",
    "manual_ref": "cash-001",
    "order_status": "Canceled",
    "payment_source": "Cash",
    "refund_amount": 50.0
  },
  "message": "Manual refund recorded successfully"
}
```

**Example error** (`400`): `POST /api/payments/refund/manual/{{payment_id}}`

Request body:

```json
{}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "REQUIRED",
        "field": "payment_source",
        "message": "is required"
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### GET `/api/payments/review`

Payments flagged `needs_review` and not yet resolved: the money moved, so each is recorded and waits for staff.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `payments.review_list`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `transaction_number`, `payment_id`, `order_id`, `invoice_id` |
| `order_id` | exact-match filter on `order_id` |
| `invoice_id` | exact-match filter on `invoice_id` |
| `client_id` | exact-match filter on `client_id` |
| `status` | exact-match filter on `status` |
| `payment_type` | exact-match filter on `payment_type` |
| `payment_source` | exact-match filter on `payment_source` |
| `payment_stage` | exact-match filter on `payment_stage` |
| `sort` | one of `created_at`, `payment_datetime`, `status`, `total` |
| `order` | `asc` (default) or `desc` |

**Example** (`200`): `GET /api/payments/review`

Answer:

```json
{
  "data": [],
  "message": "Payments retrieved",
  "pagination": {
    "cursor": null,
    "has_more": false,
    "limit": 20,
    "next_cursor": null
  }
}
```

**Example error** (`403`): `GET /api/payments/review`

Answer:

```json
{
  "data": null,
  "message": "Forbidden"
}
```

### POST `/api/payments/review/<payment_id>/resolve`

Clear a payment's review flag with a note of what was done; the reason stays on the record.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `payments.review_resolve`

**Body (`ResolveReview`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `note` | string | yes |  | max 1000 chars; not blank |

**Example error** (`400`): `POST /api/payments/review/{{payment_id}}/resolve`

Request body:

```json
{}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "REQUIRED",
        "field": "note",
        "message": "is required"
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```


## Pay link (customer payment)

**The customer's pay-balance flow**, in the order the storefront calls it:

1. Staff (a signed-in staff session with role MANAGER or above, or the tenant admin key; never the storefront key): `GET /api/pay-link/<invoice_id>/token?exp=<unix seconds>` returns a token to put in the email link. `exp` must be in the future and within the platform maximum lifetime; a dead order or invoice is refused (`409`). Minting again retires the previous token.
2. `GET /api/pay-link/<invoice_id>` (storefront key, `X-Pay-Link-Token`): `{invoice: {invoice_number, balance_due, status}, order: {order_id, allow_partial_payment, status}, client: {first_name, last_name, email}, payment_schedule}`. `payment_schedule` is `null` when the tenant has `partial_payment` off or the order does not allow it, else `{paid_percent, instalments, next, minimum_deposit, overdue, overdue_amount}`.
3. `POST /api/pay-link/<invoice_id>/intent` `{amount}` (same credentials): checks the amount against the tenant's rule and returns `{intent_token, amount, expires_in}`. Refusals carry `error_code` `BELOW_MINIMUM_DEPOSIT` (`data.minimum`), `AMOUNT_NOT_ALLOWED` (`data.allowed`) or `OVER_BALANCE`. With the `partial_payment` feature off only the whole balance is allowed.
4. The customer pays at the gateway. `POST /api/pay-link/<invoice_id>/payments` `{amount, payment_source: Helcim|Square, transaction_number, intent_token, ...}` records it (`payment_method` is always `Online`; `order_id` and `invoice_id` come from the URL and token, never the body). It charges `min(amount, balance_due)`. A payment that does not match its intent is recorded and flagged `needs_review` for staff instead of being refused after the money moved.

A token is **single use**: a successful payment consumes it (a second attempt is `403`, the same generic answer as any bad token), a failed one frees it for a retry. Every token failure (missing, malformed, expired, superseded, consumed, wrong invoice) answers the same `403` so the cause is not revealed. A server with no pay-link signing secret configured answers `500`.

Mounted at `/api/pay-link` (`/api/v1/pay-link` is the same route).

### GET `/api/pay-link/<invoice_id>`

- **Who can call it:** tenant admin key (not for staff sessions); storefront key.
- **Operation id:** `pay_link.get`

**Example** (`200`): `GET /api/pay-link/{{invoice_id}}`

Answer:

```json
{
  "data": {
    "client": {
      "email": "pat@postman.test",
      "first_name": "Pat",
      "last_name": "Postman"
    },
    "invoice": {
      "balance_due": "50.00",
      "invoice_number": "NH-261216-62548",
      "status": "Draft"
    },
    "order": {
      "allow_partial_payment": true,
      "order_id": "orders_4975be825e78",
      "status": "Draft"
    },
    "payment_schedule": {
      "instalments": [
        "{...}",
        "..."
      ],
      "minimum_deposit": "15.00",
      "next": {
        "amount_due": "15.00",
        "days_overdue": 0,
        "due_date": "2026-12-16",
        "number": 1,
        "overdue": false
      },
      "overdue": false,
      "overdue_amount": "0.00",
      "paid_percent": "0.00"
    }
  },
  "message": "Pay-link invoice retrieved"
}
```

**Example error** (`403`): `GET /api/pay-link/{{invoice_id}}`

Answer:

```json
{
  "data": null,
  "message": "Forbidden"
}
```

### POST `/api/pay-link/<invoice_id>/intent`

- **Who can call it:** tenant admin key (not for staff sessions); storefront key.
- **Operation id:** `pay_link.intent`

**Body (`PayIntent`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `amount` | decimal (number or string) | yes |  | min 0 |

**Example error** (`400`): `POST /api/pay-link/{{invoice_id}}/intent`

Request body:

```json
{
  "amount": 0
}
```

Answer:

```json
{
  "data": null,
  "message": "amount must be greater than zero"
}
```

### POST `/api/pay-link/<invoice_id>/payments`

- **Who can call it:** tenant admin key (not for staff sessions); storefront key.
- **Operation id:** `pay_link.pay`

**Body (`PayLinkPayment`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `amount` | decimal (number or string) | yes |  | min 0 |
| `payment_source` | string (enum) | yes |  | one of `Helcim`, `Square` |
| `transaction_number` | string | yes |  | max 120 chars; not blank |
| `payment_type` | string | no |  | max 60 chars; null allowed |
| `sub_total` | decimal (number or string) | no |  | null allowed |
| `tax` | decimal (number or string) | no |  | null allowed |
| `discount` | decimal (number or string) | no |  | null allowed |
| `charge_amount` | decimal (number or string) | no |  | min 0; null allowed |
| `charge_type` | string | no |  | max 60 chars; null allowed |
| `transaction_ip` | string | no |  | max 64 chars; null allowed |
| `payment_datetime` | string | no |  | max 40 chars; null allowed |
| `status` | string (enum) | no |  | one of `Pending`, `Completed`, `Failed`, `Refunded`, `Canceled`; null allowed |
| `notes` | string | no |  | max 2000 chars; null allowed |
| `transaction_gateway_detail` | any JSON | no |  | null allowed |
| `intent_token` | string | no |  | max 200 chars; null allowed |
| `payment_method` | string | no |  | null allowed |
| `order_id` | string | no |  | null allowed |
| `invoice_id` | string | no |  | null allowed |

**Example** (`201`): `POST /api/pay-link/{{invoice_id}}/payments`

Request body:

```json
{
  "amount": 10,
  "payment_source": "Helcim",
  "transaction_number": "pm-1797400938890"
}
```

Answer:

```json
{
  "data": {
    "balance_due_after": "40.00",
    "invoice_status": "Pending",
    "payment_id": "payments_f1f141758c3b"
  },
  "message": "Payment recorded"
}
```

**Example error** (`400`): `POST /api/pay-link/{{invoice_id}}/payments`

Request body:

```json
{
  "amount": 10,
  "payment_source": "Cash",
  "transaction_number": "t1"
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "INVALID_VALUE",
        "field": "payment_source",
        "message": "must be one of: Helcim, Square"
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### GET `/api/pay-link/<invoice_id>/token`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `pay_link.mint`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `exp` | Unix time (seconds) at which the token expires: in the future and within the configured maximum lifetime |

**Example** (`200`): `GET /api/pay-link/{{invoice_id}}/token`

Answer:

```json
{
  "data": {
    "pay_link_token": "<redacted>"
  },
  "message": "Pay-link token issued"
}
```

**Example error** (`400`): `GET /api/pay-link/{{invoice_id}}/token`

Answer:

```json
{
  "data": null,
  "message": "exp must be in the future and within the allowed pay-link TTL"
}
```


## Inventory: stock movements

The ledger across all items, read-only: `GET /api/inventory/stock-movements/list` (newest first; `from`/`to` are inclusive ISO dates on the creation date) and `/id/<movement_id>`. A movement is never edited or deleted. A manual stock-out (`lost`, `damaged`, `expired`, `write_off`, `theft`, or a negative `adjustment`) that would take the count below zero is refused with `409 INSUFFICIENT_STOCK`, whatever the tenant's blocking setting (losing exactly what is on hand is fine); only orders may take a count below zero, and only on a tenant that does not block. Fields: `movement_id`, `item_id`, `option_id`, `movement_type`, `delta` (signed), `resulting_balance` (the count right after this row, never recomputed), `reason`, `order_id` (sale and return rows) or `user_id` (manual rows; `api-key` for a call with the tenant admin key), `count_id` (rows written by a stock-count sign-off), `created_at`. The storefront key has no access. With the `inventory` feature off every route is `403 FEATURE_DISABLED`.

Mounted at `/api/inventory/stock-movements` (`/api/v1/inventory/stock-movements` is the same route).

### GET `/api/inventory/stock-movements/<field>/<value>`

The one read route. `field` and `value` come from the URL, or are fixed by an alias; `/list` is the
alias with neither: every record, through the same filters, order and paging.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Same view also at:** `/api/inventory/stock-movements/id/<value>`, `/api/inventory/stock-movements/list`
- **Operation id:** `stock movements.find`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `reason`, `order_id`, `movement_id` |
| `item_id` | exact-match filter on `item_id` |
| `option_id` | exact-match filter on `option_id` |
| `movement_type` | exact-match filter on `movement_type` |
| `order_id` | exact-match filter on `order_id` |
| `user_id` | exact-match filter on `user_id` |
| `sort` | one of `created_at`, `delta`, `movement_type` |
| `order` | `asc` (default) or `desc` |
| `from` | ISO date `YYYY-MM-DD`, inclusive: only records created on or after it (400 when not a date) |
| `to` | ISO date `YYYY-MM-DD`, inclusive: only records created on or before it (400 when not a date) |
| `exact` | `true`: an exact match on the looked-up value instead of a contains match (`1`, `true`, `yes`) |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `item_id` | any JSON |
| `option_id` | any JSON |
| `movement_type` | any JSON |
| `delta` | any JSON |
| `resulting_balance` | any JSON |
| `reason` | any JSON |
| `order_id` | any JSON |
| `user_id` | any JSON |
| `movement_id` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `count_id` | any JSON |

**Example** (`200`): `GET /api/inventory/stock-movements/id/{{movement_id}}`

Answer:

```json
{
  "data": {
    "count_id": null,
    "created_at": "2026-12-16T02:02:27.787933",
    "delta": 5,
    "item_id": "items_e64dfa3cb129",
    "movement_id": "stockmovements_ba1f57cc0f6d",
    "movement_type": "restock",
    "option_id": "itemoptions_2d077531de57",
    "order_id": null,
    "reason": null,
    "resulting_balance": 15,
    "updated_at": "2026-12-16T02:02:27.787933",
    "user_id": "api-key"
  },
  "message": "Stock movement retrieved"
}
```


## Inventory: stock counts

A **count** is a physical check of the shelf. It records **who** counted (`counted_by`: the staff user id, or `api-key`), **when the counting was done** (`counted_at`, which may be earlier than the entry and never in the future), and per option the figure the system held at that moment (`expected`) against the quantity found (`counted`); `variance = counted - expected`. Counting changes no stock. Every non-zero variance is a **discrepancy** that stays `open` until a signed-in staff user (`MANAGER`+, never an API key: the record says who decided) signs it off with a `decision` and a required `note`; the count is `closed` when none is open. The sign-off writes the stock movement for the **variance** (not "set to the counted figure", so sales made between counting and sign-off are kept) in one transaction with the count's line and its audit event. With `settings.inventory.count_signoff_by_other` the signer must differ from `counted_by` (`403`).

| Decision | Allowed when | Movement written |
|---|---|---|
| `write_off`, `lost`, `damaged`, `expired`, `theft` | short (variance below 0) | the same-named movement (out) |
| `found` | over | `adjustment` (in) |
| `unrecorded_restock` | over | `restock` (in) |
| `count_error` | short or over | none: the count was wrong and the system's figure stands |

A decision of the wrong direction is `400`; signing an already-signed line is `409`; a line with no variance needs no decision. A count has 1 to 500 lines, each option once, and every option must track stock (`422` otherwise). The audit log records `stock_count_recorded` and `stock_count_resolved`.

Mounted at `/api/inventory/counts` (`/api/v1/inventory/counts` is the same route).

### GET `/api/inventory/counts/<field>/<value>`

The one read route. `field` and `value` come from the URL, or are fixed by an alias; `/list` is the
alias with neither: every record, through the same filters, order and paging.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Same view also at:** `/api/inventory/counts/id/<value>`, `/api/inventory/counts/list`
- **Operation id:** `stock counts.find`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `count_id`, `note`, `counted_by` |
| `counted_by` | exact-match filter on `counted_by` |
| `sort` | one of `created_at`, `counted_at` |
| `order` | `asc` (default) or `desc` |
| `status` | exact-match filter on `status` |
| `exact` | `true`: an exact match on the looked-up value instead of a contains match (`1`, `true`, `yes`) |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `count_id` | any JSON |
| `note` | any JSON |
| `counted_by` | any JSON |
| `counted_at` | any JSON |
| `lines` | any JSON |
| `closed_at` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |
| `status` | any JSON |
| `open_lines` | any JSON |

**Example** (`200`): `GET /api/inventory/counts/id/{{count_id}}`

Answer:

```json
{
  "data": {
    "closed_at": null,
    "count_id": "stockcounts_c92d33bcd723",
    "counted_at": "2026-12-16T02:02:28.168481",
    "counted_by": "api-key",
    "created_at": "2026-12-16T02:02:28.168521",
    "lines": [
      {
        "counted": 9,
        "decision": null,
        "decision_note": null,
        "expected": 13,
        "item_id": "items_e64dfa3cb129",
        "item_name": "Postman Stock Cake 1797400947726",
        "movement_id": null,
        "option_id": "itemoptions_2d077531de57",
        "option_name": "Box of 6",
        "resolved_at": null,
        "resolved_by": null,
        "variance": -4
      }
    ],
    "note": "Postman count",
    "open_lines": 1,
    "status": "open",
    "updated_at": "2026-12-16T02:02:28.168670"
  },
  "message": "Stock count retrieved"
}
```

### POST `/api/inventory/counts/create`

Record a count: the system's figure is read per option now; each difference is a discrepancy awaiting sign-off.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `inventory_counts.create`

**Body (`CountBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `counted_at` | string | no |  | max 40 chars; null allowed |
| `note` | string | no |  | max 500 chars; null allowed |
| `lines` | object[] | yes |  | max 500 entries |
| `lines[].item_id` | string | yes |  | max 64 chars; not blank |
| `lines[].option_id` | string | yes |  | max 64 chars; not blank |
| `lines[].counted` | integer | yes |  | min 0; digits as text also accepted |

**Example** (`201`): `POST /api/inventory/counts/create`

Request body:

```json
{
  "lines": [
    {
      "counted": 9,
      "item_id": "items_e64dfa3cb129",
      "option_id": "itemoptions_2d077531de57"
    }
  ],
  "note": "Postman count"
}
```

Answer:

```json
{
  "data": {
    "closed_at": null,
    "count_id": "stockcounts_c92d33bcd723",
    "counted_at": "2026-12-16T02:02:28.168481",
    "counted_by": "api-key",
    "created_at": "2026-12-16T02:02:28.168521",
    "lines": [
      {
        "counted": 9,
        "decision": null,
        "decision_note": null,
        "expected": 13,
        "item_id": "items_e64dfa3cb129",
        "item_name": "Postman Stock Cake 1797400947726",
        "movement_id": null,
        "option_id": "itemoptions_2d077531de57",
        "option_name": "Box of 6",
        "resolved_at": null,
        "resolved_by": null,
        "variance": -4
      }
    ],
    "lines_counted": 1,
    "lines_open": 1,
    "lines_with_variance": 1,
    "note": "Postman count",
    "status": "open",
    "tenant_id": "a",
    "updated_at": "2026-12-16T02:02:28.168670"
  },
  "message": "Stock count recorded"
}
```

**Example error** (`400`): `POST /api/inventory/counts/create`

Request body:

```json
{
  "lines": [
    {
      "counted": 1,
      "item_id": "items_e64dfa3cb129",
      "option_id": "itemoptions_2d077531de57"
    },
    "..."
  ]
}
```

Answer:

```json
{
  "data": null,
  "message": "option itemoptions_2d077531de57 is counted twice"
}
```

### POST `/api/inventory/counts/resolve/<count_id>`

Sign off discrepancies with a decision each; every decision writes its stock movement in the same transaction.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `inventory_counts.resolve`

**Body (`ResolveBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `resolutions` | object[] | yes |  | max 500 entries |
| `resolutions[].item_id` | string | yes |  | max 64 chars; not blank |
| `resolutions[].option_id` | string | yes |  | max 64 chars; not blank |
| `resolutions[].decision` | string (enum) | yes |  | one of `write_off`, `lost`, `damaged`, `expired`, `theft`, `found`, `unrecorded_restock`, `count_error` |
| `resolutions[].note` | string | yes |  | max 500 chars; not blank |

**Example error** (`403`): `POST /api/inventory/counts/resolve/{{count_id}}`

Request body:

```json
{
  "resolutions": [
    {
      "decision": "theft",
      "item_id": "items_e64dfa3cb129",
      "note": "till camera",
      "option_id": "itemoptions_2d077531de57"
    }
  ]
}
```

Answer:

```json
{
  "data": null,
  "error_code": "ROLE_FORBIDDEN",
  "message": "Signing off a stock count needs a signed-in staff user: the record says who decided"
}
```


## Delivery

Delivery prices come from the tenant's delivery settings (base price, price per km, free-delivery threshold, maximum distance, default fee when geocoding fails). Distance is measured from the tenant's store address to the geocoded delivery address; beyond the maximum distance the order is refused. Delivery tax follows the tenant's tax settings.

Mounted at `/api/delivery` (`/api/v1/delivery` is the same route).

### POST `/api/delivery/estimate`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER); storefront key.
- **Operation id:** `delivery.estimate`

**Body (`EstimateRequest`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `civic_number` | string | yes |  | max 20 chars; not blank |
| `street_name` | string | yes |  | max 120 chars; not blank |
| `town` | string | yes |  | max 120 chars; not blank |
| `province` | string | yes |  | max 60 chars; not blank |
| `postal_code` | string | yes |  | max 20 chars; not blank |
| `country` | string | yes |  | max 60 chars; not blank |
| `latitude` | number | no |  | between -90 and 90; null allowed |
| `longitude` | number | no |  | between -180 and 180; null allowed |
| `address_id` | string | no |  | max 100 chars; null allowed |
| `geocode_source` | string | no |  | max 20 chars; null allowed |

**Example** (`200`): `POST /api/delivery/estimate`

Request body:

```json
{
  "civic_number": "5",
  "country": "Canada",
  "latitude": 46.0984,
  "longitude": -64.7131,
  "postal_code": "E1A 1A1",
  "province": "NB",
  "street_name": "Elm St",
  "town": "Dieppe"
}
```

Answer:

```json
{
  "data": {
    "distance_km": 5.2,
    "fee": 9.0,
    "geocode_source": "payload",
    "in_range": true
  },
  "message": "Delivery estimate calculated"
}
```

**Example error** (`400`): `POST /api/delivery/estimate`

Request body:

```json
{
  "town": "Dieppe"
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "REQUIRED",
        "field": "civic_number",
        "message": "is required"
      },
      "..."
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```


## Order tracking

Mounted at `/api/tracking` (`/api/v1/tracking` is the same route).

### GET `/api/tracking/<order_id>`

- **Who can call it:** tenant admin key (not for staff sessions); storefront key.
- **Same view also at:** `/api/tracking/api/orders/<order_id>/tracking`
- **Operation id:** `tracking.get`

**Example** (`200`): `GET /api/tracking/{{order_id}}`

Answer:

```json
{
  "data": {
    "canceled": false,
    "delivery_date": "2027-01-15",
    "delivery_method": "Pickup",
    "order_id": "orders_119512440efc",
    "order_number": "NH-261216-13647",
    "status": "In Preparation",
    "steps": [
      {
        "state": "done",
        "status": "Placed"
      },
      "..."
    ],
    "updated_at": "2026-12-16T02:01:57.630174"
  },
  "message": "Order tracking info"
}
```

**Example error** (`404`): `GET /api/tracking/orders_missing`

Answer:

```json
{
  "data": null,
  "message": "Order not found"
}
```


## Notifications and inquiries

**Inquiries (storefront contact and custom-order form).** `POST /api/notifications/inquiry` is open to the storefront key without an order token. It stores the inquiry, answers `201` and then sends two emails fire-and-forget (to the business, and a confirmation to the customer); an email failure never changes the answer. Staff read them with `GET /api/notifications/inquiries` (same as `/inquiries/list`, paginated) and `/inquiries/<inquiry_id>`.

**Order emails.** `POST /api/notifications/order-confirmation` sends the confirmation (needs the order credential, and is gated by the tenant setting `email.send_order_confirmation`, default on; when off the answer is `{success: false, skipped: true, reason}`). Order-update emails are sent by the order update routes themselves when the tenant setting `email.send_order_update` is on (default off); their "view my order" link uses a freshly minted read-scope link token. Email text is in the tenant's languages and branding.

Mounted at `/api/notifications` (`/api/v1/notifications` is the same route).

### GET `/api/notifications/inquiries/<field>/<value>`

The one read route. `field` and `value` come from the URL, or are fixed by an alias; `/list` is the
alias with neither: every record, through the same filters, order and paging.

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Same view also at:** `/api/notifications/email/<value>`, `/api/notifications/inquiries`, `/api/notifications/inquiries/<value>`, `/api/notifications/inquiries/id/<value>`, `/api/notifications/inquiries/list`, `/api/notifications/status/<value>`
- **Operation id:** `inquiries.find`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `limit` | page size (default and maximum from the tenant's pagination settings) |
| `cursor` | opaque `next_cursor` of the previous page |
| `q` | case-insensitive text search over `first_name`, `last_name`, `email`, `subject`, `message` |
| `status` | exact-match filter on `status` |
| `email` | exact-match filter on `email` |
| `sort` | one of `received_at`, `status`, `last_name` |
| `order` | `asc` (default) or `desc` |
| `exact` | `true`: an exact match on the looked-up value instead of a contains match (`1`, `true`, `yes`) |

**Record in the answer (`data`)**

| Field | Type |
|---|---|
| `inquiry_id` | any JSON |
| `client_id` | any JSON |
| `first_name` | any JSON |
| `last_name` | any JSON |
| `email` | any JSON |
| `message` | any JSON |
| `subject` | any JSON |
| `phone` | any JSON |
| `expected_date` | any JSON |
| `expected_location` | any JSON |
| `received_at` | any JSON |
| `internal_email_sent_at` | any JSON |
| `internal_email_status` | any JSON |
| `customer_email_sent_at` | any JSON |
| `customer_email_status` | any JSON |
| `status` | any JSON |
| `status_updated_at` | any JSON |
| `created_at` | any JSON |
| `updated_at` | any JSON |

**Example** (`200`): `GET /api/notifications/inquiries/id/{{inquiry_id}}`

Answer:

```json
{
  "data": {
    "client_id": null,
    "created_at": "2026-12-16T02:02:18.445338",
    "customer_email_sent_at": null,
    "customer_email_status": "failed",
    "email": "ines.1797400938440@example.test",
    "expected_date": null,
    "expected_location": null,
    "first_name": "Ines",
    "inquiry_id": "inquiries_5f9839d708cd",
    "internal_email_sent_at": null,
    "internal_email_status": "failed",
    "last_name": "Postman",
    "message": "A cake for twelve, please.",
    "phone": null,
    "received_at": "2026-12-16T02:02:18.445270",
    "status": "received",
    "status_updated_at": null,
    "subject": "Custom cake",
    "updated_at": "2026-12-16T02:02:18.457842"
  },
  "message": "Inquiry retrieved"
}
```

**Example error** (`404`): `GET /api/notifications/inquiries/id/inquiries_missing`

Answer:

```json
{
  "data": null,
  "message": "Inquiry not found"
}
```

### POST `/api/notifications/inquiries/<inquiry_id>/status`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `inquiries.set_status`

**Body (`InquiryStatusBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `status` | string (enum) | yes |  | one of `received`, `read`, `actioned`, `complete` |

### PUT `/api/notifications/inquiries/<inquiry_id>/status`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `inquiries.set_status`

**Body (`InquiryStatusBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `status` | string (enum) | yes |  | one of `received`, `read`, `actioned`, `complete` |

**Example** (`200`): `PUT /api/notifications/inquiries/{{inquiry_id}}/status`

Request body:

```json
{
  "status": "actioned"
}
```

Answer:

```json
{
  "data": {
    "client_id": null,
    "created_at": "2026-12-16T02:02:18.445338",
    "customer_email_sent_at": null,
    "customer_email_status": "failed",
    "email": "ines.1797400938440@example.test",
    "expected_date": null,
    "expected_location": null,
    "first_name": "Ines",
    "inquiry_id": "inquiries_5f9839d708cd",
    "internal_email_sent_at": null,
    "internal_email_status": "failed",
    "last_name": "Postman",
    "message": "A cake for twelve, please.",
    "phone": null,
    "received_at": "2026-12-16T02:02:18.445270",
    "status": "actioned",
    "status_updated_at": "2026-12-16T02:02:18.584152",
    "subject": "Custom cake",
    "updated_at": "2026-12-16T02:02:18.584429"
  },
  "message": "Inquiry status updated"
}
```

### PATCH `/api/notifications/inquiries/<inquiry_id>/status`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `inquiries.set_status`

**Body (`InquiryStatusBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `status` | string (enum) | yes |  | one of `received`, `read`, `actioned`, `complete` |

**Example** (`200`): `PATCH /api/notifications/inquiries/{{inquiry_id}}/status`

Request body:

```json
{
  "status": "read"
}
```

Answer:

```json
{
  "data": {
    "client_id": null,
    "created_at": "2026-12-16T02:02:18.445338",
    "customer_email_sent_at": null,
    "customer_email_status": "failed",
    "email": "ines.1797400938440@example.test",
    "expected_date": null,
    "expected_location": null,
    "first_name": "Ines",
    "inquiry_id": "inquiries_5f9839d708cd",
    "internal_email_sent_at": null,
    "internal_email_status": "failed",
    "last_name": "Postman",
    "message": "A cake for twelve, please.",
    "phone": null,
    "received_at": "2026-12-16T02:02:18.445270",
    "status": "read",
    "status_updated_at": "2026-12-16T02:02:18.563673",
    "subject": "Custom cake",
    "updated_at": "2026-12-16T02:02:18.563862"
  },
  "message": "Inquiry status updated"
}
```

**Example error** (`400`): `PATCH /api/notifications/inquiries/{{inquiry_id}}/status`

Request body:

```json
{
  "status": "weird"
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "INVALID_VALUE",
        "field": "status",
        "message": "must be one of: received, read, actioned, complete"
      }
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### POST `/api/notifications/inquiry`

The shop's custom-product / contact form: saved, then a boutique email and a customer email (never fail the 201).

- **Who can call it:** tenant admin key (not for staff sessions); storefront key.
- **Operation id:** `inquiries.submit`

**Body (`InquiryForm`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `first_name` | string | yes |  | max 100 chars; not blank |
| `last_name` | string | yes |  | max 100 chars; not blank |
| `email` | email | yes |  | max 254 chars |
| `message` | string | yes |  | max 1000 chars; not blank |
| `subject` | string | no |  | max 200 chars; null allowed |
| `phone` | string | no |  | max 30 chars; null allowed |
| `expected_date` | string | no |  | max 100 chars; null allowed |
| `expected_location` | string | no |  | max 200 chars; null allowed |

**Example** (`201`): `POST /api/notifications/inquiry`

Request body:

```json
{
  "email": "ines.1797400938440@example.test",
  "first_name": "Ines",
  "last_name": "Postman",
  "message": "A cake for twelve, please.",
  "subject": "Custom cake"
}
```

Answer:

```json
{
  "data": {
    "client_id": null,
    "created_at": "2026-12-16T02:02:18.445338",
    "customer_email_sent_at": null,
    "customer_email_status": "failed",
    "email": "ines.1797400938440@example.test",
    "expected_date": null,
    "expected_location": null,
    "first_name": "Ines",
    "inquiry_id": "inquiries_5f9839d708cd",
    "internal_email_sent_at": null,
    "internal_email_status": "failed",
    "last_name": "Postman",
    "message": "A cake for twelve, please.",
    "phone": null,
    "received_at": "2026-12-16T02:02:18.445270",
    "status": "received",
    "status_updated_at": null,
    "subject": "Custom cake",
    "updated_at": "2026-12-16T02:02:18.457842"
  },
  "message": "Inquiry sent successfully"
}
```

**Example error** (`400`): `POST /api/notifications/inquiry`

Request body:

```json
{
  "first_name": "x"
}
```

Answer:

```json
{
  "data": {
    "errors": [
      {
        "code": "REQUIRED",
        "field": "last_name",
        "message": "is required"
      },
      "..."
    ]
  },
  "error_code": "VALIDATION_FAILED",
  "message": "The request does not fit this resource"
}
```

### POST `/api/notifications/order-confirmation`

Send the order's confirmation email (admin key, or the storefront key with the order's real token).

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER); storefront key.
- **Operation id:** `notifications.order_confirmation`

**Body (`OrderConfirmationBody`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `order_id` | string | yes |  | max 64 chars; not blank |


## Analytics and reports

Read-only reports over the tenant's orders. Dates are `YYYY-MM-DD`. Report routes under `/api/stats/stats/...` accept the same window parameters (`filter_type`, `filter_value`, `year`, `start`, `end`, `status`; `period` for the `by/<period>` routes, one of `daily`, `weekly`, `monthly`, `yearly`) and answer `400` for a bad value rather than failing. A `VIEWER` sees activity but not money: `total_revenue`, `revenue_recognition`, `top_items`, `revenue_by_period` and `total_clients` are hidden for that role. Results are cached per tenant for a short time (default 60 seconds), so a report can lag a write by up to that long.

**Period report.** `GET /api/stats/period-report?from=YYYY-MM-DD&to=YYYY-MM-DD` (MANAGER and above; both dates required, at most 366 days, tenant-local days, inclusive). For payments dated in the window (Completed, refunds excluded) and orders created in it: `payments.count`, `payments.total`, `payments.tax_paid`, `payments.fees_by_payment_source[]` (`payment_source`, `fees`: the sum of `charge_amount`), `payments.by_payment_type[]` (`payment_type`, `total`) and `delivery_orders` (delivery orders not canceled). Two **snapshots as of now**, not limited by the window: `outstanding` (invoices Pending, Sent or Overdue with a balance left: `count`, `balance_due`, `age_buckets[]` of `0-30`, `31-60`, `61-90`, `90+` days since the invoice was created) and `committed_revenue` (`count`, `total`, `statuses`: orders in Payment Received or In Preparation, at the invoice's `total_before_charge`, or the order's line total when it has no invoice). Cached per tenant like the other reports.

Mounted at `/api/stats` (`/api/v1/stats` is the same route).

### GET `/api/stats/by-market`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `stats.by_market`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `period` | report grouping: `daily`, `weekly`, `monthly` or `yearly` (400 otherwise) |

**Example** (`200`): `GET /api/stats/by-market`

Answer:

```json
{
  "data": [],
  "message": "Revenue by market"
}
```

### GET `/api/stats/dashboard`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= VIEWER).
- **Operation id:** `stats.dashboard`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `period` | report grouping: `daily`, `weekly`, `monthly` or `yearly` (400 otherwise) |

**Example** (`200`): `GET /api/stats/dashboard`

Answer:

```json
{
  "data": {
    "order_status_counts": {
      "Canceled": 3,
      "Completed": 0,
      "Confirmed": 1,
      "Delivered": 0,
      "Deposit Received": 0,
      "Draft": 4,
      "In Preparation": 1,
      "In Transit": 0,
      "Payment Received": 0,
      "Placed": 1,
      "Ready for delivery": 0,
      "Ready for pick-up": 0
    },
    "recent_orders": [
      {
        "client_name": "Pia Preorder",
        "created_at": "2026-12-16",
        "order_id": "orders_7b2676b9817b",
        "status": "Draft",
        "total": 5.0
      },
      "..."
    ],
    "revenue_recognition": {
      "Cancelled": 0.0,
      "Draft": 50.0,
      "Overdue": 50.0,
      "Paid": 0.0,
      "Pending": 0.0,
      "Refunded": 100.0,
      "Sent": 0.0
    },
    "top_items": [
      {
        "name": "tip",
        "sold": 6
      }
    ],
    "total_clients": 10,
    "total_items": 1,
    "total_orders": 10,
    "total_revenue": 0.0
  },
  "message": "Dashboard stats"
}
```

**Example error** (`403`): `GET /api/stats/dashboard`

Answer:

```json
{
  "data": null,
  "message": "Forbidden"
}
```

### GET `/api/stats/period-report`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `stats.period_report`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `from` | ISO date `YYYY-MM-DD`, inclusive: only records created on or after it (400 when not a date) |
| `to` | ISO date `YYYY-MM-DD`, inclusive: only records created on or before it (400 when not a date) |

### GET `/api/stats/revenue`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `stats.revenue`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `period` | report grouping: `daily`, `weekly`, `monthly` or `yearly` (400 otherwise) |

**Example** (`200`): `GET /api/stats/revenue`

Answer:

```json
{
  "data": [
    {
      "amount": 0.0,
      "label": "Jan 2026"
    },
    "..."
  ],
  "message": "Revenue trend"
}
```

**Example error** (`400`): `GET /api/stats/revenue`

Answer:

```json
{
  "data": null,
  "message": "Invalid period ''. Valid values: daily, monthly, weekly, yearly"
}
```

### GET `/api/stats/revenue-by-source`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `stats.revenue_by_source`

**Example** (`200`): `GET /api/stats/revenue-by-source`

Answer:

```json
{
  "data": [
    {
      "amount": 5.0,
      "source": "Helcim"
    },
    "..."
  ],
  "message": "Revenue by source"
}
```

### GET `/api/stats/stats/average-order-value`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `stats.average_order_value`

**Example** (`200`): `GET /api/stats/stats/average-order-value`

Answer:

```json
{
  "data": {
    "average_order_value": "22.5"
  },
  "message": "Average order value"
}
```

### GET `/api/stats/stats/order-value-distribution`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `stats.order_value_distribution`

**Example** (`200`): `GET /api/stats/stats/order-value-distribution`

Answer:

```json
{
  "data": {
    "0-50": 10,
    "101-200": 0,
    "201-500": 0,
    "501+": 0,
    "51-100": 0
  },
  "message": "Order value distribution"
}
```

### GET `/api/stats/stats/orders-per-client`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `stats.orders_per_client`

**Example** (`200`): `GET /api/stats/stats/orders-per-client`

Answer:

```json
{
  "data": {
    "c1": 1,
    "clients_0514e3a316f2": 1,
    "clients_5454bb2afa6a": 2,
    "clients_8d2be443ea5c": 1,
    "clients_dceff1ac97ba": 2,
    "clients_e4eb44b99b57": 2,
    "clients_f20423e31f0f": 1
  },
  "message": "Orders per client"
}
```

### GET `/api/stats/stats/orders-per-item`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `stats.orders_per_item`

**Example** (`200`): `GET /api/stats/stats/orders-per-item`

Answer:

```json
{
  "data": {
    "tip": 9
  },
  "message": "Orders per item"
}
```

### GET `/api/stats/stats/orders/advanced`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `stats.orders_advanced`

**Example** (`200`): `GET /api/stats/stats/orders/advanced`

Answer:

```json
{
  "data": {
    "average": "22.5",
    "median": "5",
    "quartiles": {
      "Q1": "5",
      "Q2": "5",
      "Q3": "50"
    },
    "total_count": 10
  },
  "message": "Advanced order statistics"
}
```

### GET `/api/stats/stats/repeat-customers`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `stats.repeat_customers`

**Example** (`200`): `GET /api/stats/stats/repeat-customers`

Answer:

```json
{
  "data": [
    "clients_5454bb2afa6a",
    "..."
  ],
  "message": "Repeat customers"
}
```

### GET `/api/stats/stats/revenue-per-client`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `stats.revenue_per_client`

**Example** (`200`): `GET /api/stats/stats/revenue-per-client`

Answer:

```json
{
  "data": {
    "c1": "0",
    "clients_0514e3a316f2": "5",
    "clients_5454bb2afa6a": "10",
    "clients_8d2be443ea5c": "5",
    "clients_dceff1ac97ba": "100",
    "clients_e4eb44b99b57": "100",
    "clients_f20423e31f0f": "5"
  },
  "message": "Revenue per client"
}
```

### GET `/api/stats/stats/revenue/by/<period>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `stats.revenue_by`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `status` | exact-match filter on `status` |
| `filter_type` | which date window narrows the orders: `day`, `month`, `range`, `hour`, `season`, `trimester`, `semester`, `month_range`, `weekday_last_week` (400 when the value it needs is missing) |

**Example** (`200`): `GET /api/stats/stats/revenue/by/month`

Answer:

```json
{
  "data": {
    "average": "22.5",
    "median": "5",
    "quartiles": {
      "Q1": "5",
      "Q2": "5",
      "Q3": "50"
    },
    "total_count": 10
  },
  "message": "Revenue grouped by month"
}
```

### GET `/api/stats/stats/status-distribution`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `stats.status_distribution`

**Example** (`200`): `GET /api/stats/stats/status-distribution`

Answer:

```json
{
  "data": {
    "Canceled": 3,
    "Completed": 0,
    "Confirmed": 1,
    "Delivered": 0,
    "Deposit Received": 0,
    "Draft": 4,
    "In Preparation": 1,
    "In Transit": 0,
    "Payment Received": 0,
    "Placed": 1,
    "Ready for delivery": 0,
    "Ready for pick-up": 0
  },
  "message": "Order status distribution"
}
```

### GET `/api/stats/stats/top-items/by/<period>`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= MANAGER).
- **Operation id:** `stats.top_items_by`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `top` | how many entries to return (default 5) |
| `status` | exact-match filter on `status` |
| `filter_type` | which date window narrows the orders: `day`, `month`, `range`, `hour`, `season`, `trimester`, `semester`, `month_range`, `weekday_last_week` (400 when the value it needs is missing) |

**Example** (`200`): `GET /api/stats/stats/top-items/by/month`

Answer:

```json
{
  "data": [
    {
      "item_id": "tip",
      "name": "tip",
      "sold": 9
    }
  ],
  "message": "Top items grouped by month"
}
```


## Audit log

Mounted at `/api/audit` (`/api/v1/audit` is the same route).

### GET `/api/audit/events`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= SUPER_ADMIN).
- **Operation id:** `audit.events`

**Example** (`200`): `GET /api/audit/events`

Answer:

```json
{
  "data": [
    {
      "actor_kind": "STAFF",
      "actor_role": "SUPER_ADMIN",
      "actor_user_id": "users_dc8888c073d3",
      "actor_username": "pmsuper",
      "attempted_username": null,
      "attempted_workspace": null,
      "changes": [
        "{...}",
        "..."
      ],
      "client_ip": "10.9.2.10",
      "event_id": "20261216T060226476155Z-cf0658b9",
      "event_type": "audit_read",
      "failure_reason": null,
      "occurred_at": "2026-12-16T06:02:26.476155+00:00",
      "operator": null,
      "outcome": "success",
      "platform_staff": true,
      "request_id": "7a7bed11c0214940",
      "target_id": null,
      "target_type": "audit",
      "tenant_id": "a",
      "user_agent": "Quart"
    },
    "..."
  ],
  "message": "Audit events",
  "pagination": {
    "cursor": null,
    "has_more": true,
    "limit": 20,
    "next_cursor": "eyJ0ZW5hbnRfaWQiOiAiYSIsICJldmVudF9pZCI6ICIyMDI2MTIxNlQwNjAyMjU3MjUxMzBaLTRiZjdjZDVkIn0="
  }
}
```

**Example error** (`400`): `GET /api/audit/events`

Answer:

```json
{
  "data": null,
  "message": "from and to are required (ISO 8601)"
}
```

### GET `/api/audit/events/export`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= SUPER_ADMIN).
- **Operation id:** `audit.export`

**Example** (`200`): `GET /api/audit/events/export`

### GET `/api/audit/user-events`

- **Who can call it:** tenant admin key, or console key + staff bearer token (role >= ADMIN).
- **Operation id:** `audit.user_events`


## Platform: tenants (operators)

For Nahoana operators only: the platform key plus a signed-in operator's bearer token (a `SUPER_ADMIN` of the operator tenant). Never reachable with a tenant key. These routes create no tenant data through the tenant tables; they manage tenants themselves: list and read, `suspend` / `reactivate`, issue and revoke keys, `enter` (`{entry}`: a support session inside a tenant as `SUPER_ADMIN` with no user record created, read-only when the tenant is suspended or offboarding; every call is audited against the operator), `export`, `offboard` and `delete` (after the retention period; `RETENTION_NOT_REACHED` before it). Changes use optimistic versioning (`409 TENANT_VERSION_CONFLICT`: read again and retry); a wrong lifecycle step is `409 TENANT_STATE`. `POST /api/platform/setup-db` creates the shared tables (idempotent) and takes the platform key and `X-Platform-Operator`.

Mounted at `/api/platform/tenants` (`/api/v1/platform/tenants` is the same route).

### GET `/api/platform/tenants`

- **Who can call it:** platform key + operator bearer token, or console key + operator bearer token.
- **Operation id:** `platform_tenants.list`

**Query parameters**

| Parameter | Meaning |
|---|---|
| `rotation_due` | `true`: only tenants that have a key due for rotation |

**Example** (`200`): `GET /api/platform/tenants`

Answer:

```json
{
  "data": [
    {
      "active_keys": {
        "admin": 1,
        "ecom": 1
      },
      "config_version": 7,
      "created_at": "2026-12-16T02:01:56.141132",
      "delete_after": null,
      "deleted_at": null,
      "export_location": null,
      "keys": [
        "{...}",
        "..."
      ],
      "name": "Tenant A",
      "offboarded_at": null,
      "rotation_due": [],
      "slug": "a",
      "status": "active",
      "tenant_id": "a",
      "updated_at": "2026-12-16T02:02:01.339597"
    },
    "..."
  ],
  "message": "Tenants"
}
```

**Example error** (`401`): `GET /api/platform/tenants`

Answer:

```json
{
  "data": null,
  "error_code": "SESSION_REQUIRED",
  "message": "A session is required"
}
```

### GET `/api/platform/tenants/<tenant_id>`

- **Who can call it:** platform key + operator bearer token, or console key + operator bearer token.
- **Operation id:** `platform_tenants.get`

**Example** (`200`): `GET /api/platform/tenants/{{target_tenant_id}}`

Answer:

```json
{
  "data": {
    "active_keys": {
      "admin": 1,
      "ecom": 1
    },
    "config_version": 7,
    "created_at": "2026-12-16T02:01:56.141132",
    "delete_after": null,
    "deleted_at": null,
    "export_location": null,
    "keys": [
      {
        "age_days": 0,
        "created_at": "2026-12-16T02:01:56.295593",
        "key_id": "<redacted>",
        "label": "test",
        "revoked_at": null,
        "rotation_due": false,
        "scope": "admin",
        "status": "active"
      },
      "..."
    ],
    "name": "Tenant A",
    "offboarded_at": null,
    "rotation_due": [],
    "slug": "a",
    "status": "active",
    "tenant_id": "a",
    "updated_at": "2026-12-16T02:02:01.339597"
  },
  "message": "Tenant"
}
```

### POST `/api/platform/tenants/<tenant_id>/delete`

Delete an offboarded tenant's records and keys once the retention period has ended and its export is
still in the bucket. The registry row stays, as `deleted`, with its settings cleared.

- **Who can call it:** platform key + operator bearer token.
- **Operation id:** `platform_tenants.delete`

**Body (`DeleteTenant`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `confirm` | string | yes |  | max 100 chars |

### POST `/api/platform/tenants/<tenant_id>/enter`

Open a staff session in the tenant for the signed-in operator, as a support entry with role SUPER_ADMIN.
The tenant gets no user record. A tenant that is suspended or offboarding can be entered, read-only.

- **Who can call it:** platform key + operator bearer token, or console key + operator bearer token.
- **Operation id:** `platform_tenants.enter`

**Body (`EnterTenant`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `entry` | string | no |  | max 100 chars |

**Example** (`200`): `POST /api/platform/tenants/{{target_tenant_id}}/enter`

Request body:

```json
{
  "entry": "nahoana-support"
}
```

Answer:

```json
{
  "data": {
    "access_token": "<redacted>",
    "expires_at": "2026-12-16T02:32:21",
    "mfa_required": false,
    "read_only": false,
    "tenant": {
      "config_version": 7,
      "slug": "a",
      "status": "active",
      "tenant_id": "a"
    },
    "user": {
      "client_id": "",
      "created_at": "2026-12-16T02:02:21.464600",
      "email": "",
      "failed_login_count": 0,
      "firstname": "Nahoana Support",
      "last_failed_login_at": null,
      "last_login_at": null,
      "lastname": "",
      "locked": false,
      "locked_until": null,
      "mfa": "none",
      "otp_expiry": null,
      "phone": "",
      "role": "SUPER_ADMIN",
      "status": "active",
      "tenant_id": "a",
      "updated_at": "2026-12-16T02:02:21.464607",
      "user_id": "platform:nahoana-support",
      "username": "nahoana-support"
    }
  },
  "message": "Entered tenant"
}
```

**Example error** (`400`): `POST /api/platform/tenants/{{target_tenant_id}}/enter`

Request body:

```json
{
  "entry": "nobody-here"
}
```

Answer:

```json
{
  "data": null,
  "message": "entry must be one of: nahoana-support"
}
```

### POST `/api/platform/tenants/<tenant_id>/export`

A copy of the tenant's records in the offboarding bucket; the tenant keeps running.

- **Who can call it:** platform key + operator bearer token.
- **Operation id:** `platform_tenants.export`

### POST `/api/platform/tenants/<tenant_id>/keys`

- **Who can call it:** platform key + operator bearer token.
- **Operation id:** `platform_tenants.issue_key`

**Body (`IssueKey`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `scope` | string (enum) | yes |  | one of `admin`, `ecom` |
| `label` | string | no |  | max 100 chars |

### POST `/api/platform/tenants/<tenant_id>/keys/<key_id>/revoke`

- **Who can call it:** platform key + operator bearer token.
- **Operation id:** `platform_tenants.revoke_key`

**Body (`RevokeKey`)**

| Field | Type | Required | Default | Rules |
|---|---|---|---|---|
| `allow_last` | boolean | no |  |  |

### POST `/api/platform/tenants/<tenant_id>/offboard`

Export, then stop the tenant (its keys and staff sessions stop) and start the retention period.

- **Who can call it:** platform key + operator bearer token.
- **Operation id:** `platform_tenants.offboard`

### POST `/api/platform/tenants/<tenant_id>/reactivate`

- **Who can call it:** platform key + operator bearer token.
- **Operation id:** `platform_tenants.reactivate`

**Example** (`200`): `POST /api/platform/tenants/{{target_tenant_id}}/reactivate`

Answer:

```json
{
  "data": {
    "changed": true,
    "config_version": 9,
    "created_at": "2026-12-16T02:01:56.141132",
    "delete_after": null,
    "deleted_at": null,
    "export_location": null,
    "name": "Tenant A",
    "offboarded_at": null,
    "slug": "a",
    "status": "active",
    "tenant_id": "a",
    "updated_at": "2026-12-16T02:02:23.573456"
  },
  "message": "Tenant active"
}
```

### POST `/api/platform/tenants/<tenant_id>/suspend`

- **Who can call it:** platform key + operator bearer token.
- **Operation id:** `platform_tenants.suspend`

**Example** (`200`): `POST /api/platform/tenants/{{target_tenant_id}}/suspend`

Request body:

```json
{
  "reason": "Postman check"
}
```

Answer:

```json
{
  "data": {
    "changed": true,
    "config_version": 8,
    "created_at": "2026-12-16T02:01:56.141132",
    "delete_after": null,
    "deleted_at": null,
    "export_location": null,
    "name": "Tenant A",
    "offboarded_at": null,
    "slug": "a",
    "status": "suspended",
    "tenant_id": "a",
    "updated_at": "2026-12-16T02:02:22.661849"
  },
  "message": "Tenant suspended"
}
```

**Example error** (`403`): `POST /api/platform/tenants/{{target_tenant_id}}/suspend`

Request body:

```json
{}
```

Answer:

```json
{
  "data": null,
  "message": "Forbidden"
}
```


## Service routes

### GET `/api/versions`

- **Who can call it:** any valid key.

**Example** (`200`): `GET /api/versions`

Answer:

```json
{
  "data": {
    "cacheable": [
      "GET /api/categories/<field>/<value>",
      "..."
    ],
    "default_version": "v1",
    "deletes": {
      "DELETE /api/categories/bulk-delete": "soft",
      "DELETE /api/categories/delete/<category_id>": "soft",
      "DELETE /api/categories/purge/<category_id>": "hard",
      "DELETE /api/customization-groups/delete/<customization_group_id>": "soft",
      "DELETE /api/discounts/bulk-delete": "soft",
      "DELETE /api/discounts/delete/<discount_id>": "soft",
      "DELETE /api/discounts/purge/<discount_id>": "hard",
      "DELETE /api/invoices/delete/<invoice_id>": "soft",
      "DELETE /api/invoices/purge/<invoice_id>": "hard",
      "DELETE /api/items/delete/<item_id>": "soft",
      "DELETE /api/orders/cancel/<order_id>": "soft"
    },
    "legacy_alias": {
      "enabled": true,
      "serves": "v1"
    },
    "routes": [
      {
        "route": "GET /api/categories/list/status/<value>",
        "versions": "{...}"
      },
      "..."
    ],
    "versions": [
      {
        "deprecated_on": null,
        "effective_status": "current",
        "status": "current",
        "successor": null,
        "sunset": null,
        "version": "v1"
      }
    ]
  },
  "message": "API versions"
}
```

### GET `/api/health`

- **Who can call it:** none (open).

**Example** (`200`): `GET /api/health`

Answer:

```json
{
  "status": "ok"
}
```

### POST `/api/health`

- **Who can call it:** none (open).

### PUT `/api/health`

- **Who can call it:** none (open).

### DELETE `/api/health`

- **Who can call it:** none (open).

### GET `/api/platform/audit/events`

Events with no tenant (platform key only; the key check is in check_api_key).

- **Who can call it:** platform key + operator bearer token.
- **Operation id:** `platform_audit.events`

**Example** (`200`): `GET /api/platform/audit/events`

Answer:

```json
{
  "data": [],
  "message": "Platform audit events",
  "pagination": {
    "cursor": null,
    "has_more": false,
    "limit": 20,
    "next_cursor": null
  }
}
```

**Example error** (`401`): `GET /api/platform/audit/events`

Answer:

```json
{
  "data": null,
  "error_code": "SESSION_REQUIRED",
  "message": "A session is required"
}
```

### GET `/`

- **Who can call it:** none (open).

### POST `/api/platform/setup-db`

Idempotent bootstrap of every table of this environment: the platform
tables and the shared tenant tables (all tenants' records live in the
same tables, keyed by tenant_id). Platform key only; it only ever creates
missing tables. Adding a tenant needs no table.

- **Who can call it:** platform key + `X-Platform-Operator` header.


---

# Appendix A: error codes

| `error_code` | Meaning |
|---|---|
| `SESSION_REQUIRED` | staff route called without a session token |
| `SESSION_EXPIRED` | token unknown, expired, or past the absolute cap |
| `SESSION_REVOKED` | token revoked (logout, disable, role change, ...) |
| `TENANT_SUSPENDED` |  |
| `ROLE_FORBIDDEN` |  |
| `FEATURE_DISABLED` |  |
| `EMAIL_TAKEN` |  |
| `USERNAME_TAKEN` |  |
| `PASSWORD_TOO_WEAK` |  |
| `RATE_LIMITED` |  |
| `DUPLICATE_SEND` | the same invoice mail to the same recipient within a minute (409) |
| `NO_BALANCE_DUE` | a balance reminder for an invoice with nothing left to pay (409) |
| `PARTIAL_PAYMENT_NOT_ALLOWED` | a balance reminder for an order that is not on a partial-payment plan (409) |
| `INVOICE_NOT_PAYABLE` | the order or invoice is cancelled, refunded or credited (409) |
| `EMAIL_SEND_FAILED` | the mail could not be sent: nothing was delivered (502) |
| `OUTSIDE_DELIVERY_AREA` | a delivery address farther than the tenant's max_distance_km |
| `OPERATOR_REQUIRED` | setup-db without X-Platform-Operator |
| `OPERATOR_FORBIDDEN` | a platform call whose bearer is not a Nahoana operator |
| `TENANT_READ_ONLY` | a write in a tenant that is suspended or offboarding |
| `RETENTION_NOT_REACHED` | deleting an offboarded tenant before its retention period ends |
| `EXPORT_FAILED` | the offboarding export could not be written (nothing changed) |
| `TENANT_VERSION_CONFLICT` | the tenant was changed by someone else since it was read (409): read again, retry |
| `TENANT_STATE` | the tenant's status does not allow that action |
| `WINDOW_TOO_LARGE` | audit read or export over the allowed number of days |
| `LAST_OPERATOR` | the change would leave the operator tenant without an active SUPER_ADMIN |
| `LAST_ADMIN` | the change would leave the tenant without an active ADMIN |
| `API_VERSION_SUNSET` | the API version in the URL was retired (410); data names the replacement |
| `API_ROUTE_RETIRED` | this route no longer exists in the requested version (410) |
| `INSUFFICIENT_STOCK` | inventory.block_on_insufficient_stock: an order line asks for more than is on hand (data.short) |
| `ITEM_UNAVAILABLE` | an item marked is_available=false was added to an order |
| `BELOW_MINIMUM_DEPOSIT` | a payment intent for less than the tenant's minimum deposit (data.minimum) |
| `AMOUNT_NOT_ALLOWED` | a payment intent for an amount the tenant's rule does not allow (data.allowed) |
| `OVER_BALANCE` | a payment intent for more than the balance due |
| `VALIDATION_FAILED` | the body or query does not fit the route's schema; data.errors[] says where |
| `VERSION_CONFLICT` | If-Match no longer matches: the record changed since it was read (412); data.current_etag |
| `IF_MATCH_REQUIRED` | this route insists on If-Match (428) |
