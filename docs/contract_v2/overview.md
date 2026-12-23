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
