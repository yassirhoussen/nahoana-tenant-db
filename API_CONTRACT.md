# Nahoana Tenant API Contract (nahoana-tenant-db)

**Base URL:** `https://<lambda-endpoint>/api`  
**Auth:** All requests require `X-API-KEY: <key>` header (except `/health` and `/`). **Every key belongs to exactly one tenant, and the key alone selects the tenant** — callers never send a tenant ID, and a `tenant_id` field in any request body is ignored. Every record returned by the API carries a read-only `tenant_id` (the owning tenant, always the caller's own). Each tenant has keys of two scopes: **admin** (unrestricted within its tenant; admin console, scripts) and **ecom** (the storefront, `nahoana-core-front`), restricted to the storefront's own endpoint allowlist (order/preorder/payment/invoice create & lookup, item/category/market/discount lookups, delivery estimate, inquiry) — any other endpoint returns `403` for this key. An unknown, revoked or suspended-tenant key returns `401`. A record belonging to another tenant is never returned: looking one up by ID returns `404`. A separate **platform key** reaches only `/api/platform/*`.
**Order capability token:** requests made with the ecom key against order/invoice/payment/notification endpoints that resolve to a specific order must also send `X-Order-Token: <token>`, matching the `access_token` returned once by `POST /api/orders/create` / `POST /api/preorders/create` at order creation. Gated endpoints: `GET /orders/full/<id>`, `GET /orders/id/<id>`, `PUT /orders/update/<id>`, `GET /invoices/id/<id>`, `POST /invoices/create`, `GET /payments/order/<id>`, `POST /payments/create`, `POST /notifications/order-confirmation`. The admin key is exempt from this check. Orders created before this was introduced have no token and are unreachable via the ecom key (admin key still works). The four **read-only** endpoints in that list (`GET /orders/full/<id>`, `GET /orders/id/<id>`, `GET /invoices/id/<id>`, `GET /payments/order/<id>`) additionally accept a second, derived, **scoped** form of `X-Order-Token` — a mailable order-view link token minted by the admin key via `GET /api/orders/<order_id>/link-token?scope=read|pay|full` (§2). Any scope satisfies the read endpoints. `POST /payments/create` and `PUT /orders/update/<order_id>/tip` additionally accept this derived form when its scope is `pay` or better (`payment_source` must also be `Helcim`/`Square` for the payments endpoint specifically — see its own section). `PUT /orders/update/<order_id>/items` additionally accepts it only when its scope is `full` specifically. The derived form is never accepted, at any scope, on the general `PUT /orders/update/<id>`, `POST /invoices/create`, or `POST /notifications/order-confirmation`.
**Content-Type:** `application/json`

---

## Revision History

| Version | Date | Author | Summary |
|---|---|---|---|
| 7.7 | 2026-12-09 | Romy Lai (yha) | **One response structure, and user-route hardening (Phase 4 step 4.1, nahoana-tenant-db).** **Every JSON response**, success or error, is now `{"message", "data"}` (`data` is `null` on errors; `pagination`, `error_code`, `path`, `missing` and similar sit beside them); `GET /api/health` alone stays `{"status": "ok"}`. Changed shapes: the auth errors (`401`/`403`), `404`, `500` and `418` were `{"error": ...}`; `POST /api/items/create` answered `{"type", "message", "result"}`, now `{"message", "data": <item>}` (`201`); `POST /api/delivery/estimate` `422` and the deprecated `/api/admin/*` `410` keep their message in `message`; `POST /api/platform/setup-db` is `{"message", "data": {"tables", "errors"}}` (`500` when `errors` is not empty, `data` still present). **Users:** `POST /users/create` answers `{"message", "data": <user>}` (`201`; `200` when a deleted account is reactivated), not the bare user object, and reads only `username`, `email`, `first_name`/`firstname`, `last_name`/`lastname`, `phone`, `role`, `status`, `mfa`, `client_id` (the user ID is always generated; a password, one-time code, password hash or `tenant_id` in the payload is ignored); `role` defaults to `VIEWER` (was `USER`, which does not exist and failed). `PUT /users/update/<id>` accepts only the profile fields; `PUT /users/<id>/role`, `/status` and `/mfa` accept only their own field. Any other field returns `400` naming it (it used to be written onto the user, including role and password hash). `PUT /users/bulk-update` applies the same field list per entry. Names sent as `first_name`/`last_name` are now stored. `POST /users/verify-otp` answers `{"message", "data": {"redirect", "user"}}`. `POST /users/forgot-password` answers the same `200` (no `user_id`) whether or not the email is registered; `POST /users/reset-password` answers one generic `400` for a wrong code, an unknown email or an expired code. One-time codes and reset codes are stored hashed and are single use. `PUT /users/<id>/revoke-admin` demotes to `VIEWER` (it failed before). |
| 7.6 | 2026-12-08 | Romy Lai (yha) | **Fixes found by the Phase 3 live checks (nahoana-tenant-db).** `POST /api/invoices/create`: `invoice_number` is now the documented per-tenant `<PREFIX>-<YYMMDD>-<5 digits>` (was `INV-<unix seconds>`, which could repeat within one second). `GET /api/invoices/generate/<order_id>` (preview): `invoice_number` is now `null` (the number is assigned when the invoice is saved; the old preview value never matched it). `GET /api/clients/get/by/email|phone/<value>`: returned `500` on every match; now `200` with one client (an active record before a merged one, then the oldest). `POST /api/items/create` without a `sku` no longer fails (`400`). Noted, unchanged: `POST /api/items/create` answers under `result`, not `data`. |
| 7.5 | 2026-12-07 | Romy Lai (yha) | **Shared tables (Phase 3, nahoana-tenant-db).** All tenants' records now live in the same tables, keyed by `tenant_id` (taken from the API key, never from the request). **New IDs are longer:** `<table>_<12 hex characters>` (e.g. `orders_3f9a1c07b2de`) instead of 6; existing IDs are unchanged. Consumers must not assume an ID length. Two tenants may now use the same discount code, SKU, client email or gateway transaction number. **`POST /api/setup-db` removed** (and `SETUP_COMPLETED` with it): `POST /api/platform/setup-db` (platform key) creates every table of the environment, once. No other request/response shape changes. |
| 7.4 | 2026-12-07 | Romy Lai (yha) | **Per-tenant storefront routes.** The routes the ecom (storefront) key may call can now differ per tenant: the default list plus routes the tenant has enabled, minus routes it has turned off. A call outside that set still returns `403`. Token-mint endpoints, `POST /api/setup-db`, and `/api/users/`, `/api/admin/`, `/api/platform/` routes can never be enabled for an ecom key. No request/response shape changes. |
| 7.3 | 2026-12-07 | Romy Lai (yha) | **Typed models (no route changes).** Response shapes are normalized by the new model classes: `orderItems[].customizations[]` is always `{customization_group_id, group_name, selections: [{choice_id, choice_name, quantity}]}` (other keys dropped); invoice `items[].discounts[]` is `{discount_id, name, scope, type, amount}` and `items[].customizations[]` is `{group_name, summary}`; a market's `location` is an address object (now includes `address_id`, `{}` when unset) and `extra_dates[]` entries are `{date, label, hours}`. An address with no `province` is no longer defaulted to `NB`. |
| 7.2 | 2026-12-07 | Romy Lai (yha) | **Multi-tenancy Phase 2: tenant settings and branding.** No route or payload shape changes. Tax rate, tip/delivery taxability, delivery pricing, the store address used for delivery distance, the order-number prefix and the order-email on/off flags are now each tenant's own settings, so the values in responses (`tax`, delivery `fee`, `order_number` prefix, …) differ per tenant. Internal notifications (payment received, inquiries) go to the tenant's `email.orders_group`, else its contact email; the order-update email's link lifetime is the tenant's `links.order_view_expiry_seconds`. All emails carry the tenant's branding and come from its own verified sender or a shared platform sender, with the tenant's contact email as Reply-To. Pay-link and order-view link tokens are signed with a per-tenant key: a token issued by one tenant is refused (`403`) by every other. |
| 7.1 | 2026-12-07 | Romy Lai (yha) | Every record in a response (orders, clients, items, categories, discounts, payments, invoices, markets, users, inquiries, client credit entries) now includes a read-only `tenant_id`: the owning tenant, always the caller's. Additive. A `tenant_id` in a request body, on create or update, is still ignored. |
| 7.0 | 2026-12-07 | Romy Lai (yha) | **Multi-tenancy Phase 1 (nahoana-tenant-db)** (docs/MULTI_TENANCY_ROADMAP.md). API keys are now per tenant (stored hashed; the key selects the tenant); the deployment-wide `X_API_KEY_ADMIN` / `X_API_KEY_ECOM` env keys are gone. Request and response shapes are unchanged: `tenant_id` never appears in responses (changed in 7.1) and is ignored in request bodies. `POST /api/setup-db` now requires the tenant's admin key and creates that tenant's tables. New `POST /api/platform/setup-db` (platform key only) creates the platform tables. |
| 6.0 | 2026-11-28 | Romy Lai (yha) | **Atomic duplicate-transaction rejection** (docs/PAYMENT_INTEGRITY_BACKEND_REQUEST.md). Simultaneous `POST /api/payments/create` / `POST /api/pay-link/<invoice_id>/payments` requests carrying one `Helcim`/`Square` `transaction_number` now record exactly one payment, and that number stays unusable after a refund or cancel. The duplicate `409` gains `"code": "duplicate_transaction"` and, when the recorded payment belongs to the request's own order, `payment_id`. The pay-link endpoint returns this instead of "no outstanding balance" when the same transaction is what paid the invoice off. Additive; `message` unchanged. |
| 5.9 | 2026-11-14 | Romy Lai (yha) | **`GET /api/orders/list`'s `?q=` search now also matches `order_number`.** Previously matched only `order_id` and client full name; `order_number` was confirmed live and displayed in `sw-admin-console` but not searchable. Same substring, case-insensitive match semantics as the existing fields. No new endpoint or query param — `order_number` is a third field the existing `q` already checks. `GET /list/<status>` and `GET /list/client/<client_id>` don't support `?q=` at all and are unaffected. See docs/FIX_ORDERS_LIST_ORDER_NUMBER_SEARCH.md. |
| 5.8 | 2026-08-19 | Romy Lai (yha) | **`full` scope + two new self-service edit endpoints, per docs/ORDER_SELF_SERVICE_EDIT_DB_LAMBDA_IMPLEMENTATION_PLAN.md.** `GET /api/orders/<order_id>/link-token` now accepts `&scope=full` (item add/remove/quantity/product changes, pickup↔delivery switching, promo-code entry). **`PUT /api/orders/update/<order_id>/items`** (§2) — an existing admin-only route, now also reachable via a `full`-scope derived token; gains a strict field allowlist (`orderItems`, `order_id`, `delivery_method`, `delivery_date`, `delivery_address`, `delivery_note`, `discount_ids` — `order_id` tolerated, not required, for BFF callers that merge every URL-templated param into the body too), `409` (not `400`) once the order leaves `Draft`, and a response with recomputed `order_total`/`balance_due`/`summary`. Preserves any existing tip line across the `orderItems` replace, since the caller can never resend one through this endpoint (found live-testing, fixed same PR). **`PUT /api/orders/update/<order_id>/tip`** (§2) — new, `pay`-scope (or better), `{"tip_amount": <number>, "order_id": <optional, tolerated>}` only. Both endpoints auto-resync the linked invoice if one exists. **Price-trust hardening**: real catalogue item prices are now always server-derived on both new/existing item-edit endpoints, for every caller including the admin key — a submitted `price` is ignored. A new admin-console-only `tip`-style sentinel line (ad-hoc price reduction) is never accepted via the derived-token path on `PUT .../items`, even at `full` scope. |
| 5.7 | 2026-08-18 | Romy Lai (yha) | **Order-view link token gains a `scope` claim (§2), per docs/ORDER_SELF_SERVICE_TIERS_REQUEST.md.** `GET /api/orders/<order_id>/link-token` now takes `&scope=read\|pay` (default `read`; `full` reserved, `400` if requested — not built yet). Token format changes from 2-segment `<exp>.<hmac_hex>` to 3-segment `<exp>.<scope>.<hmac_hex>` — **breaking, not backward compatible** with pre-5.7 tokens (self-healing: old tokens are single-live and ≤7-day TTL, so they age out or get superseded within one resend cycle, no migration needed). `pay` implies `read`. **`POST /payments/create` now conditionally accepts this derived token** — the one write endpoint that does — but only when scope is `pay` **and** `payment_source` is `Helcim`/`Square` (`payment_method` forced to `Online` server-side); this second condition exists because the general payment endpoint was never built to trust an unvetted `payment_source`/`payment_method` the way the pay-link namespace's endpoint (§16) already is. All other write endpoints unaffected — still never accept the derived form at any scope. |
| 5.6 | 2026-08-14 | Romy Lai (yha) | **Derived order-view link token (§2).** New `GET /api/orders/<order_id>/link-token?exp=<unix_ts>` (admin key only) mints a self-describing, single-live `<exp>.<hmac_hex>` token — a second, mailable, **read-only** form of `X-Order-Token`, for orders that never had a real `access_token` issued (e.g. admin-created Draft orders). Accepted on the four read endpoints only (`GET /orders/full/<id>`, `GET /orders/id/<id>`, `GET /invoices/id/<id>`, `GET /payments/order/<id>`); never accepted on any write endpoint (`PUT /orders/update/<id>`, `POST /invoices/create`, `POST /payments/create`, `POST /notifications/order-confirmation` still require the real `access_token`). Re-minting supersedes and immediately invalidates the previous token for that order; the token is also revoked the instant the order is canceled. New `Order.active_order_link_exp` field and `ORDER_LINK_TOKEN_SECRET`/`MAX_ORDER_LINK_TTL_SECONDS` config. |
| 5.5 | 2026-08-13 | Romy Lai (yha) | **`sort_order` on `ItemOption`** (Gap 4, docs/CATEGORY_ITEM_SORT_ORDER_REQUEST.md), scope extension to v5.4. New nullable integer `sort_order` field, scoped within one `item_id` (no cross-item meaning). Accepted on `POST /create` (inline `options[]`), `POST /create-item-option`, `PUT /update-item-option/<item_id>`, and `PUT /update/<item_id>` (the existing full-`options[]`-resubmission path `sw-admin-console` already uses on every item edit save). An omitted `sort_order` on a newly-created option defaults to append-to-end (`max(sort_order among this item's options) + 1`, `0` if none set), never `0` outright. `options[]` is now always returned sorted ascending by `sort_order` (name-alpha tiebreak when `null`/equal) on every endpoint that returns an Item — not a separate opt-in. Existing options require a backfill (`scripts/backfill_sort_order.py`, extended to cover options). |
| 5.4 | 2026-08-13 | Romy Lai (yha) | **`sort_order` on Category and Item** (docs/CATEGORY_ITEM_SORT_ORDER_REQUEST.md). New nullable integer `sort_order` field on both objects, settable via `POST /create`/`PUT /update/<id>`/bulk endpoints. `GET /api/categories/list`, `GET /api/items/list`, and `GET /api/items/list/category/<category_id>` now always sort ascending by `sort_order`, with name-alpha as the tiebreak when `sort_order` is `null`/equal — replaces the previously-undefined scan order on all three. `Item.sort_order` is only meaningful within one `category_id`; no cross-category uniqueness is enforced. On create (single or bulk), an omitted `sort_order` defaults to append-to-end (`max(sort_order in scope) + 1`, `0` if none set) — never `0` outright, so new rows don't jump to the front. `PUT /bulk-update` on both domains was already a genuine partial-field update (confirmed, not changed). `GET /<item_id>/customization-groups` now guarantees groups and each group's nested `choices` are sorted ascending by their existing `sort_order` field on every read (write side was already correct). Existing rows require a one-off backfill (`scripts/backfill_sort_order.py`) to populate `sort_order`; until backfilled, `null` rows sort after any row with an explicit value. |
| 5.3 | 2026-07-23 | Romy Lai (yha) | `POST /api/pay-link/<invoice_id>/payments` (§16) now accepts and stores the same optional fee-breakdown/gateway-detail fields the general `POST /api/payments/create` endpoint already does: `sub_total`, `tax`, `discount`, `charge_amount`, `charge_type`, `payment_type` (now overridable, still defaults to `"Credit Card"`), `transaction_ip`, `payment_datetime`, `status`, `notes`, `transaction_gateway_detail`. All optional and backward compatible — the previously-documented 3-field request (`amount`, `payment_source`, `transaction_number`) still works unchanged. No response shape change. |
| 5.2 | 2026-07-22 | Romy Lai (yha) | **New `/api/pay-link/...` namespace (§16)** — a separate, self-serve payment flow for `sw-ecom-lambda`'s pay-balance page, authenticated by a new single-use `X-Pay-Link-Token` header instead of `X-Order-Token`. Three endpoints: `GET /<invoice_id>/token` (admin-only mint), `GET /<invoice_id>` (read), `POST /<invoice_id>/payments` (charge). Also: `POST /api/payments/create` gained two new `409` rejections — invoice/order no longer payable (`Canceled` order or `Cancelled`/`Refunded`/`Credited` invoice), and duplicate `transaction_number`. |
| 5.1 | 2026-07-17 | Romy Lai (yha) | **`delivery_method` filter on `GET /api/orders/list`.** New `?delivery_method=Delivery\|Pickup` query param, combinable with existing filters/sort/pagination. `Delivery` matches `Order.delivery_method` exactly (case-insensitive); `Pickup` matches any value starting with `"Pickup"` (case-insensitive), covering pickup-location strings like `"Pickup - Boyce Farmers Market — Fredericton"`. Other values are ignored. Closes a gap where the BFF's order list "Delivery method" dropdown sent this param but the backend silently ignored it. |
| 5.0 | 2026-07-17 | Romy Lai (yha) | **`delivery_date` range filter and sort on `GET /api/orders/list`.** New `?delivery_date_from`/`?delivery_date_to` (`YYYY-MM-DD`, inclusive) filters on `Order.delivery_date`, independent of and combinable with the existing `?from`/`?to` (which remain scoped to `created_at` — unchanged). Orders with no `delivery_date` are excluded whenever either delivery-date param is set. New `?sort=delivery_date&order=asc\|desc` (default `asc`) for a deterministic server-side sort applied before pagination; orders with no `delivery_date` sort last regardless of `order`. An unrecognized `sort` value is a no-op (unsorted). `GET /list/client/<client_id>` and `GET /list/<status>` are unaffected. |
| 4.9 | 2026-07-16 | Romy Lai (yha) | **New `Completed` order status for picked-up pickup orders.** `OrderStatus.COMPLETED` (`"Completed"`) is a new terminal status, parallel to `Delivered` but specific to the pickup flow — it no longer aliases `Delivered`. Transition graph updated: `Ready for pick-up` → `Completed` (was previously, incorrectly, `Ready for pick-up` → `Delivered`); `Delivered` remains the terminal status reached only via `In Transit` (delivery flow). `Completed` is terminal (no further transitions), blocks item updates and order cancellation the same way `Delivered` does, and is now included in the refund-eligible order-status set on both `DELETE /payments/refund/<id>` and `POST /payments/refund/manual/<id>` (alongside `Deposit Received`, `Payment Received`, `Delivered`). Added to the `status_counts` bucket in `GET /api/stats/dashboard`; also fixed a pre-existing gap in that same bucket where `Deposit Received` orders were falling through to the catch-all branch instead of their own key. |
| 4.8 | 2026-07-15 | Romy Lai (yha) | **Clone-order creation no longer emails by default; explicit confirm endpoint hardened.** `POST /api/preorders/create` accepts optional `suppress_confirmation` (bool, default `false`) to skip the fire-and-forget order-confirmation email — for flows that pre-create a scratch `Draft` order before the customer confirms. Response `data` now documents the existing `notification` field. `POST /api/notifications/order-confirmation` is now documented, added to the ecom key's allowlist, and hardened: it's now an order-capability-token-gated endpoint (`X-Order-Token` required for the ecom key), request body is now `order_id` only (`client_id` no longer accepted — always derived from the order record), and it now correctly passes the token through so the emailed order link resolves. |
| 4.7 | 2026-07-14 | Romy Lai (yha) | **Per-BFF API key scoping + order capability token.** `X_API_KEY` split into `X_API_KEY_ADMIN` (unrestricted) and `X_API_KEY_ECOM` (restricted to the storefront's endpoint allowlist, `403` on anything else). New `access_token_hash` field on Order (never exposes the plaintext); `POST /api/orders/create` and `POST /api/preorders/create` now return a one-time plaintext `access_token` in the response. All order/invoice/payment endpoints reachable by the ecom key that resolve to a specific order now require a matching `X-Order-Token` header (`GET /orders/full/<id>`, `GET /orders/id/<id>`, `PUT /orders/update/<id>`, `GET /invoices/id/<id>`, `POST /invoices/create`, `GET /payments/order/<id>`, `POST /payments/create`) — `403` if missing/mismatched. Admin key is exempt from the token check. Orders created before this version have no token and are only reachable via the admin key. |
| 1.0 | 2026-05-21 | Yassir Abdullah | Initial contract |
| 1.1 | 2026-05-25 | Yassir Abdullah | Payment create: document `amount`, `sub_total`, `tax`, `charge_type`, `charge_amount`, `payment_stage`, `payment_type`, `invoice_id` fields. Invoice status auto-updated on payment create. Order status set to `Payment Received` on payment create. |
| 1.2 | 2026-05-25 | Yassir Abdullah | Preorder: `is_taxable` now resolved from item master — not required in payload. Fixed `OrderItem` contract. |
| 1.3 | 2026-05-26 | Yassir Abdullah | Cursor-based pagination added to all `/list` endpoints. New `pagination` envelope in all list responses. `?limit` and `?cursor` query params documented throughout. Config-driven page size limits (`MAX_PAGE_SIZE=100`, `DEFAULT_PAGE_SIZE=20`). |
| 1.4 | 2026-05-26 | Yassir Abdullah | Invoice list — search/filter params (`?q`, `?client_id`, `?order_id`, `?status`, `?from`, `?to`). Orders list — date range + source filters (`?from`, `?to`, `?source`) on all three list variants; `source` field added to Order object. Clients list — fuzzy search `?q`. Client merge — two new endpoints (GET merge-preview, POST merge) + `duplicate_hint` on GET by ID. Refund — `reason` field added; full refund only documented. Invoice status — canonicalized Title case; `Pending`, `Sent`, `Overdue`, `Cancelled` added. Payments list — new `GET /api/payments/list` paginated endpoint. Stats dashboard — `?period=hourly\|daily\|weekly\|monthly` + `revenue_by_period` field. |
| 1.5 | 2026-05-26 | Yassir Abdullah | Items — `is_front_visible` field added to Item object (default `true`); `?front_visible=true\|false` filter added to `GET /list`, `GET /list/available`, and `GET /list/category/<id>`. Invoices list — `client_name` field now included on every invoice in `GET /list` responses (both fast path and filtered path). Refund — full cascade implemented; order status gate enforced (`Payment Received` or `Delivered` only); refund amount = `total_before_charge` (charge_amount non-refundable); auto-cascades payment → `Refunded`, invoice → `Refunded`, order → `Canceled`; richer response body with `refund_amount` and `charge_amount_retained`. |
| 1.6 | 2026-05-26 | Yassir Abdullah | Client merge — batch merge support: `secondary_ids` array replaces `secondary_id` (legacy single-string form still accepted). `merge-preview` accepts multiple `secondary_id` query params; response restructured to `secondaries[]` array + `all_safe` flag. Merge now validates all secondaries before any write and rolls back atomically on failure. Client list — merged records excluded by default; new `?include_merged=true` opt-in. Payment model — `client_id` field added; persisted on create and carried forward on refund. |
| 1.7 | 2026-05-26 | Yassir Abdullah | Payment model — `payment_source` field added to identify the gateway/channel that processed the transaction (`Helcim`, `Square`, `Cash`, `E-Transfer`, `Internal`). Carried forward on refund records so callers know which system to route the reversal through. Refund response now includes `payment_source`. New `PaymentSource` constant class in `src/models/constants.py`. |
| 1.8 | 2026-05-27 | Yassir Abdullah | Payment create — internal notification email hook added. When an order transitions to `Payment Received`, a rich HTML + plain-text email is sent to `orders@sweetvanilladelights.ca` with full order, invoice, and payment details. Fire-and-forget — email failure never surfaces to the API caller. Template: `src/email_template/order_payment_received.py`. |
| 1.9 | 2026-05-27 | Yassir Abdullah | Manual refund endpoint added: `POST /api/payments/refund/manual/<payment_id>`. For offline payment sources (Cash, Square, E-Transfer, Internal) — records the refund in DB only; no gateway call is made. Validates `payment_source` against allowed manual sources, enforces `Completed` payment status gate, and cascades payment → `Refunded`, invoice → `Refunded`, order → `Canceled`. Request accepts optional `reason` and `manual_ref` fields; response returns a concise refund summary. |
| 2.0 | 2026-05-27 | Yassir Abdullah | Doc corrections: order status wire values are human-readable spaced strings (`Payment Received`, not `PaymentReceived`); PATCH `/status` valid-values list updated accordingly. Status string canon added to §13: orders use `Canceled` (one l), invoices use `Cancelled` (two l). |
| 2.1 | 2026-05-27 | Yassir Abdullah | Analytics — two new endpoints: `GET /revenue?period=` (revenue trend over time from Paid invoices) and `GET /revenue-by-source` (all-time breakdown by payment gateway). Dashboard extended: `order_status_counts` now pre-seeded with all statuses; `revenue_recognition` (invoice status → sum of `total_before_charge`) added; `total_revenue` sourced from Paid invoices; `recent_orders.client_name` resolved to first + last name; `revenue_by_period` now sourced from Paid invoices. Bug fix: `is_taxable` on order items was defaulting to `true` instead of being resolved from the item master on create and update — all three order write paths fixed. `OrderItem` model normalises `is_taxable` via `normalize_bool` so string `"False"` from old DynamoDB records is correctly treated as `false`. Delivery charge taxability: `DELIVERY_TAXABLE` env var now parsed as a proper boolean (`_env_bool` helper in config); `is_taxable` on delivery lines normalised at calculation time so legacy string-stored values in DynamoDB no longer cause incorrect tax. |
| 2.4 | 2026-05-30 | Yassir Abdullah | Discount engine now correctly applies `scope = "order"` discounts. Order-scope discount is prorated proportionally across catalogue lines (`line_reduction = order_reduction × line_subtotal / catalogue_subtotal`). Fixed item-scope matching to check both `discount.item_id` (single) and `discount.item_ids` (list). Fixed percent discount calculation — `discount_value` field (not `percent`) is now read. Tax is applied to `discounted_subtotal` so it reflects the post-discount price. Code lookup is case-sensitive (exact match). |
| 2.5 | 2026-06-01 | Yassir Abdullah | Bulk create/update added to Items (`POST /bulk-create`, `PUT /bulk-update`), Categories (`POST /bulk-create`, `PUT /bulk-update`), Discounts (`POST /bulk-create`, `PUT /bulk-update`), and Users (`POST /bulk-create`, `PUT /bulk-update`). All endpoints accept a single object `{}` or an array `[{}, {}]`. Partial success: failed entries are collected in an `errors[]` array alongside the `created[]` / `updated[]` results so callers know exactly what succeeded. |
| 2.6 | 2026-06-01 | Yassir Abdullah | Inquiry (custom-product / contact-us) flow added. `POST /api/notifications/inquiry` saves the inquiry to DynamoDB (`Inquiries` table) then fire-and-forgets two transactional emails (boutique internal notification + customer confirmation). Email failures never block the `201` response; `internal_email_status` and `customer_email_status` fields on the record reflect the outcome. Admin read endpoints added: `GET /api/notifications/inquiries` (paginated) and `GET /api/notifications/inquiries/<id>`. New config keys: `STORE_EMAIL`, `STORE_NAME`, `CUSTOM_PRODUCT_SUBJECT`. |
| 2.7 | 2026-06-01 | Yassir Abdullah | `POST /api/setup-db` reworked: no payload required; idempotent across all 10 domain tables (Categories, Items, Discounts, Clients, Orders, Payments, Invoices, Markets, Users, Inquiries). Per-table: creates if missing, skips silently if it already has data. Each table runs independently — failures collected in `errors[]` without aborting the rest. Blocked when `SETUP_COMPLETED` env var is truthy. Setup logic extracted to `src/utils/db_setup.py`. |
| 2.8 | 2026-06-01 | Yassir Abdullah | Inquiry status workflow added. `status` (`received` → `read` → `actioned` → `complete`) and `status_updated_at` fields added to the Inquiry object (initial value `received`). New `PATCH /api/notifications/inquiries/<id>/status` endpoint enforces the linear transition graph and returns 400 for invalid or out-of-order transitions. |
| 2.9 | 2026-06-02 | Yassir Abdullah | `GET /api/notifications/inquiries/list` added as an alias for `GET /api/notifications/inquiries` (same behaviour, same response shape). |
| 3.0 | 2026-06-03 | Yassir Abdullah | Bulk-create response shape unified across all four domains. Items and Categories now return `{"created": [...], "errors": []}` under `data` (previously returned a bare array or numeric-keyed object). Discounts and Users now always include `"errors": []` even when empty (previously omitted the key on clean runs). |
| 3.1 | 2026-06-03 | Yassir Abdullah | `build_lambda.sh` updated: auto-deploys to Lambda via `aws lambda update-function-code` after zipping. Arguments (all optional): `DEPLOY` (default `true`), `FUNCTION_NAME` (default `sw-db-lambda`), `AWS_REGION` (default `ca-central-1`). Pass `false` as first arg to build without deploying. |
| 3.2 | 2026-06-03 | Yassir Abdullah | `ItemOption` — `price_range` field added (string, default `"0"`). Intended to display a price range label (e.g. `"45-65"`) on the storefront when an option has multiple choices at different price points. Accepted on `POST /create`, `POST /create-item-option`, `PUT /update-item-option/<id>`, and `PUT /update/<id>`. Included in all Item responses under `options[]`. |
| 3.3 | 2026-06-04 | Yassir Abdullah | Customization validation fix. `validate_customizations` in `order_logic.py` now correctly treats `min/max_quantity_per_choice` as a **per-choice repetition bound** (how many times the same choice can appear) rather than a group total. Group total is enforced exclusively by `ItemOption.capacity`. Individual selection quantity must be `>= 1`. This fixes the `422 "violates min/max"` error when customers send one of each flavor (qty 1 each) on a macaron box with `min_quantity_per_choice > 1` stored as a box-size hint. |
| 3.4 | 2026-06-04 | Yassir Abdullah | Flavor/customization selections now visible in all transactional emails. `InvoiceItem` model gains `customizations` and `total` fields. `InvoiceLogic._normalize_item_line` ensures `customizations` and `total` are always present on invoice line items. `GET /api/invoices/id/<id>` backfills customizations from the live order summary for legacy invoices that predate the field. Order update (`PUT /api/orders/update/:id`) now carries forward snapshotted customizations for items re-sent without them, preventing validation failures on partial updates. Order confirmation email adds a bilingual "not an invoice" notice banner. |
| 3.5 | 2026-06-04 | Yassir Abdullah | Search and filter params added to six list endpoints. `GET /api/items/list` — `?q` (name, sku) and `?status`. `GET /api/orders/list` — `?q` (order_id, client name) and `?status`. `GET /api/categories/list` — `?q` (name, description) and `?status`. `GET /api/discounts/list` — `?q` (code, name), `?status`, and `?type`. `GET /api/users/list` — `?q` (username, email, firstname, lastname), `?status`, and `?role`. `GET /api/markets/list` — `?q` (name) and `?status`. All filters use Python-side full-scan + manual offset pagination when any filter param is present. |
| 3.6 | 2026-06-05 | Yassir Abdullah | Bug fix: `PUT /api/orders/update/<order_id>/items` now correctly accepts `price` (not `unit_price`) in `orderItems` entries, consistent with all other order write endpoints. The erroneous `unit_price` note has been removed from the endpoint documentation. |
| 3.7 | 2026-06-05 | Yassir Abdullah | Bulk choices upsert endpoint added: `PUT /<item_id>/customization-groups/<group_id>/choices/bulk-update`. Accepts an array of choice objects; patches existing choices (by `choice_id`), creates new ones (`choice_id` absent or `"new"`). Single DynamoDB write regardless of count — eliminates concurrency race conditions from sequential per-choice API calls. |
| 3.8 | 2026-06-05 | Yassir Abdullah | `POST /api/items/create` now accepts `customization_groups` (with nested `choices`) inline — item and all its customization groups/choices are created in a single call. No code change required; the model already supported it. Documented in §4. |
| 3.9 | 2026-06-07 | Yassir Abdullah | Analytics — new `GET /api/stats/by-market?period=daily\|weekly\|monthly\|yearly` endpoint. Returns revenue, order count, average order value, and top item per market (delivery method) for the requested time window. Revenue sourced from Paid invoices only. Results sorted by revenue descending. |
| 4.0 | 2026-06-26 | Romy Lai (yha) | **Partial payment support.** New `allow_partial_payment` flag on Order (default `false`); new `DEPOSIT_RECEIVED` status between `Confirmed` and `Payment Received`; new computed `balance_due` field on Invoice (read-only); new `PATCH /api/orders/<order_id>/partial-payment` endpoint to toggle the flag (gated to Draft/Payment Received). Payment cascade now conditional: full payment → `Payment Received` + `Paid` invoice; partial payment (with `allow_partial_payment=true`) → `Deposit Received` + `Pending` invoice. Orders in `Deposit Received` cannot exit until fully paid. Server recomputes and overrides `payment_stage` (never trusts client). |
| 4.2 | 2026-07-14 | Romy Lai (yha) | New `POST /api/invoices/<invoice_id>/resync` endpoint. Re-derives an invoice's `items[]` and computed totals from its linked order's current state, in place (`invoice_id`, `invoice_number`, `client_id`, `created_at`, and `status` untouched). Reuses the `POST /create` normalization path via new `InvoiceLogic.resync_invoice_fields`. Server-enforced: `400` if the linked order is not `Draft`, `409` if the invoice already has payments recorded (checked live against `PaymentDAO`, not a stored flag). |
| 4.6 | 2026-07-14 | Romy Lai (yha) | Invoice `charge_amount` is now a read-only computed field (previously frozen at invoice generation time). Recomputed live on every read as the sum of `charge_amount` across the invoice's own payments, counting a payment even after it moves to `Refunded` status (processing fees are never refunded, per store policy) — only the separate refund ledger record (`payment_stage == "Refund"`) is excluded. Fixes drift on multi-installment invoices where each payment carries a different gateway fee. `POST /create`'s `charge_amount` request field now only seeds the value before any payments exist. |
| 4.5 | 2026-07-14 | Romy Lai (yha) | New `POST /api/invoices/<invoice_id>/reconcile-status` endpoint. Idempotent status-repair tool for invoices whose `status`/`payment_stage` drifted from their own payment records (does not touch `items[]` or money fields — that's `/resync`). Recomputes `payment_stage` per payment (oldest→newest, first to cross `invoice.total` is `Full`), sets `invoice.status = "Paid"` only when balance is `<= 0` and not already terminal, and advances `order.status` forward-only to `Payment Received` only when the invoice was just set to `Paid` and the order hasn't already progressed further. Safe to call repeatedly / speculatively — returns `"changed": false` when nothing was out of sync. |
| 4.4 | 2026-07-14 | Romy Lai (yha) | **Payment cascade bug fix.** `POST /api/payments/create` now derives `new_balance_due` from the single authoritative `balance_due` computation (same value `GET` returns) instead of re-deriving it via a second, independent query that silently fell back to the full invoice total on any failure — this was leaving fully-paid invoices/payments stuck at `Pending`/`Partial` in some cases. Also fixed: a full payment no longer unconditionally forces `order.status` back to `Payment Received` — if staff had already manually advanced the order further (e.g. to `Ready for pick-up`), the order status is left unchanged; only the invoice cascades to `Paid`. |
| 4.3 | 2026-07-14 | Romy Lai (yha) | **Deposit Received blocking narrowed to `In Preparation`.** Orders in `Deposit Received` may now transition to `In Preparation` regardless of `balance_due` (the BFF's tenant-configurable `PARTIAL_PAYMENT_PREP_GATE_PERCENT` gate is the enforcement point for that step). The hard `balance_due = 0` gate still applies to every other exit from `Deposit Received` (`Ready for pick-up`, `Ready for delivery`, `In Transit`, `Delivered`, and any other status) — unchanged from v4.0. |
| 4.1 | 2026-06-26 | Romy Lai (yha) | **Complete partial payment implementation.** Step 2: Customer receipt email now branches on `payment_stage` (Partial → "Deposit received" subject + balance due; Full → "Payment confirmed"). Step 3a: Order status `DEPOSIT_RECEIVED` (new in v4.0) added to refundable order statuses in both `DELETE /refund/<id>` and `POST /refund/manual/<id>` — staff can now refund deposits before order prep starts; refundable order statuses now: `Deposit Received`, `Payment Received`, `Delivered`. Step 3b: `GET /api/invoices/<id>` and `GET /api/invoices/order/<order_id>` now include `payments[]` array with per-payment `status` and `payment_stage` for installment tracking. Step 4: New store credit system — `ClientCreditEntry` model (append-only ledger), `InvoiceStatus.CREDITED`, `Invoice.credit_entry_id`, `Client.credit_balance`, `POST /api/clients/<client_id>/credit` (issue), `POST /api/payments/redeem-credit` (atomic redemption). |
| 2.3 | 2026-05-29 | Yassir Abdullah | Discounts on orders: `discount_ids` now accepted (max one) on `POST /api/orders/create`, `PUT /api/orders/update/:id`, and `POST /api/preorders/create`. `PUT /update` supports three behaviours: apply/replace (non-empty), clear (empty array), leave-unchanged (key absent). Backend validates discount exists, `is_active`, and date range on apply. Scope mismatch is a no-op (discount stored, applies to nothing). New `GET /api/discounts/lookup?code=<str>` endpoint — returns 404 if code unknown, 410 if inactive/expired. |
| 2.2 | 2026-05-29 | Yassir Abdullah | Tips support added. Sentinel `item_id = "tip"` accepted in `orderItems` on `POST /api/orders/create`, `PUT /api/orders/update/:id`, and `POST /api/preorders/create`. Tip items bypass the item catalogue — no DynamoDB lookup required. `is_taxable` for tips is driven by the new `TIP_TAXABLE` env var (default `false`). Order summary (`GET /full/:id`) now includes `tip_amount`, `tip_tax`, and `total_before_tip` (`pre_discount_total − tip_amount`) fields. Invoice data also exposes these three fields. `option_id` and `option_name` on tip lines carry whatever string is stored (e.g. `"10%"`). Preorder `POST /create`: if `client.client_id` is present in the request body, the existing client is used and no new client record is created (returns `404` if the client_id is not found). |

---

## Standard Response Envelope

```json
{ "message": "Human readable string", "data": {} }
```

Errors use the same shape: `message` describes the failure and `data` is `null`. Extra keys sit beside them when a route has something more to say (`error_code`, `path`, `missing`, `pagination`). This holds for every endpoint, including the `401`/`403` of the API-key check, `404`, `500` and `418`; the one exception is `GET /api/health`, which answers `{"status": "ok"}`. Callers should read `message` for the text and never expect an `error` or `result` key.

---

## Pagination

All `/list` endpoints support cursor-based pagination. Cursors are opaque strings — pass them back verbatim.

**Query params (all optional):**

| Param | Type | Default | Max | Description |
|---|---|---|---|---|
| `limit` | integer | `20` | `100` | Items per page |
| `cursor` | string | _(none)_ | — | Cursor from previous response's `next_cursor`. Omit for first page. |

**Paginated response shape** — a `pagination` object is added alongside `data`:

```json
{
  "message": "...",
  "data": [ /* items */ ],
  "pagination": {
    "limit": 20,
    "cursor": null,
    "next_cursor": "eyJvcmRlcl9pZCI6Im9yZGVyc19hYmMifQ==",
    "has_more": true
  }
}
```

| Field | Description |
|---|---|
| `cursor` | The cursor sent in *this* request (`null` = first page) |
| `next_cursor` | Pass this as `?cursor=` on the next request. `null` = last page reached. |
| `has_more` | `true` if `next_cursor` is non-null |

**Example — paging through all orders:**
```
GET /api/orders/list?limit=20
→ next_cursor: "abc123"

GET /api/orders/list?limit=20&cursor=abc123
→ next_cursor: "def456"

GET /api/orders/list?limit=20&cursor=def456
→ next_cursor: null   ← last page
```

> **Note:** DynamoDB `Scan`-backed endpoints (full-table lists) may return fewer items than `limit` even when `has_more=true` — this is normal when a server-side filter is applied. Always use `next_cursor` to determine whether more pages exist, not the count of returned items.

---

## Table of Contents
1. [Clients](#1-clients)
2. [Orders](#2-orders)
3. [Preorders](#3-preorders)
4. [Items](#4-items)
5. [Categories](#5-categories)
6. [Discounts](#6-discounts)
7. [Payments](#7-payments)
8. [Invoices](#8-invoices)
9. [Markets](#9-markets)
10. [Users](#10-users)
11. [Admin](#11-admin)
12. [Analytics](#12-analytics)
13. [Shared Schemas](#13-shared-schemas)
14. [Notifications / Inquiries](#14-notifications--inquiries)
15. [DB Setup](#15-db-setup)

---

## 1. Clients

**Prefix:** `/api/clients`

---

### POST `/create`
Create a new client.

**Request**
```json
{
  "first_name": "Yassir",
  "last_name": "Abdullah",
  "email": "y@example.com",
  "phone_number": "5068983012",
  "billing_same_as_delivery": "on",
  "client_type": "individual",
  "status": "active",
  "notes": "",
  "billing_address": {
    "civic_number": "152",
    "street_name": "Arlington Cres",
    "town": "Saint John",
    "province": "NB",
    "postal_code": "E2K 0G2",
    "country": "Canada"
  }
}
```

**Response `201`**
```json
{
  "message": "client record successfully created",
  "data": { /* Client object */ }
}
```

---

### GET `/id/<client_id>`
Get a single client by ID.

If another active client shares the same **email** OR **phone_number**, a `duplicate_hint` field is included in the response `data`. The field is **omitted entirely** when no duplicate exists.

**Response `200`**
```json
{
  "message": "Client retrieved successfully",
  "data": {
    /* Client object */
    "duplicate_hint": { "client_id": "clients_xyz", "match_reason": "email" }
  }
}
```
`match_reason`: `"email"` · `"phone"` · `"both"`

---

### GET `/get/by/<action>/<action_value>`
Get a client by a dynamic field.

| `action` | `action_value` |
|---|---|
| `id` | client_id |
| `email` | email address |
| `phone` | phone number |

Several clients can share an email or phone (duplicates awaiting a merge):
the response is one of them, an active record before a merged one, then the
oldest. (Until v7.6 every email/phone match returned `500`.)

**Response `200`**
```json
{ "message": "...", "data": { /* Client object */ } }
```

---

### GET `/list`
List clients. Supports pagination, fuzzy search, and merged-record filtering.

**Query params:**

| Param | Description |
|---|---|
| `limit` | Items per page (default `20`, max `100`) |
| `cursor` | Pagination cursor from previous response |
| `q` | Case-insensitive contains match across `first_name`, `last_name`, `email`, `phone_number` |
| `include_merged` | `true` to include records with `status = "merged"` (default: excluded) |

Merged client records are hidden by default — the secondary account no longer owns any orders or invoices after a merge. Pass `?include_merged=true` for audit views.

**Response `200`**
```json
{
  "message": "Client list retrieved successfully",
  "data": [ /* Client objects */ ],
  "pagination": { /* see Pagination section */ }
}
```

---

### GET `/<client_id>/merge-preview`
Returns a preview of one or more pending merges before confirming.

**Query params:**

| Param | Description |
|---|---|
| `secondary_id` | _(required, repeatable)_ ID of a duplicate to preview. Pass multiple times, or comma-separate values. |

**Examples:**
```
GET /api/clients/clients_abc/merge-preview?secondary_id=clients_xyz
GET /api/clients/clients_abc/merge-preview?secondary_id=clients_xyz&secondary_id=clients_def
GET /api/clients/clients_abc/merge-preview?secondary_id=clients_xyz,clients_def
```

**Response `200`**
```json
{
  "message": "Merge preview ready",
  "data": {
    "primary": { /* Client object */ },
    "primary_order_count":   3,
    "primary_invoice_count": 3,
    "secondaries": [
      {
        "client":        { /* Client object */ },
        "match_reason":  "email",
        "safe_to_merge": true,
        "order_count":   1,
        "invoice_count": 1
      },
      {
        "client":        { /* Client object */ },
        "match_reason":  "phone",
        "safe_to_merge": true,
        "order_count":   0,
        "invoice_count": 0
      }
    ],
    "all_safe": true
  }
}
```

`all_safe` is `true` only when **every** secondary passes the email-or-phone check. The admin console should block the confirm action when `all_safe` is `false`.

`match_reason` per secondary: `"email"` · `"phone"` · `"both"` · `"none"`

This endpoint never returns a `400` for a non-matching pair — use `safe_to_merge` / `all_safe` to gate the UI.

---

### POST `/<client_id>/merge`
Execute a client merge. Re-points all orders, invoices, and payments from every secondary to the primary. Secondary records are **not deleted** — they remain queryable for audit with `status = "merged"` and `merged_into` set to the primary's `client_id`.

All secondaries are validated before any write. If a write fails mid-merge, every already-saved record is rolled back atomically.

**Request**
```json
{
  "primary_id":    "clients_abc",
  "secondary_ids": ["clients_xyz", "clients_def"],
  "confirm":       true
}
```

| Field | Required | Notes |
|---|---|---|
| `primary_id` | ✅ | The client record that will be kept |
| `secondary_ids` | ✅ | Array of duplicate client IDs to absorb. Must contain at least one entry. |
| `confirm` | ✅ | Must be `true` — acts as a safeguard against accidental merges |

> **Backwards compatible:** `"secondary_id": "clients_xyz"` (single string) is still accepted and treated as a one-element array.

**Error cases:**
- `400` — `confirm: true` missing
- `400` — `primary_id` appears in `secondary_ids`
- `400` — `secondary_ids` contains duplicates
- `400` — any secondary does not share email or phone with the primary
- `404` — primary or any secondary not found

**Response `200`**
```json
{
  "message": "Accounts merged successfully",
  "data": {
    "primary_id":     "clients_abc",
    "secondary_ids":  ["clients_xyz", "clients_def"],
    "orders_moved":   3,
    "invoices_moved": 2,
    "payments_moved": 2
  }
}
```

---

### PUT `/update/<client_id>`
Update client fields (first_name, last_name, email, phone_number, billing_address).

**Request** — send only fields to change:
```json
{
  "first_name": "Romy",
  "email": "romy@example.com"
}
```

**Response `200`**
```json
{ "message": "User updated", "data": { /* Client object */ } }
```

---

### PUT `/<client_id>/add-note`
Append a note to the client record.

**Request**
```json
{ "notes": { "note": "Prefers email contact" } }
```

**Response `200`**
```json
{ "message": "...", "data": { /* Client object */ } }
```

---

### POST `/<client_id>/credit`
Issue store credit to a client. Creates an append-only ledger entry (positive amount = credit issued).

**Request**
```json
{
  "amount": "50.00",
  "reason": "Refund credit — payment pmt_abc123",
  "source_payment_id": "pmt_abc123",
  "valid_until": "2026-12-31T23:59:59"
}
```

**Fields:**
- `amount` (required): Decimal string, must be `> 0`
- `reason` (required): Free-text reason (e.g., "Refund credit — payment X")
- `source_payment_id` (optional): Link to the original payment; if provided, validates `amount <= payment.total`
- `valid_until` (optional): ISO datetime string; credit expiry date for reporting (not enforced on redemption)

**Response `201`**
```json
{
  "message": "Credit issued successfully",
  "data": {
    "credit_id": "credit_abc123",
    "client_id": "client_def456",
    "amount": "50.00",
    "reason": "Refund credit — payment pmt_abc123",
    "source_payment_id": "pmt_abc123",
    "redeemed_via_payment_id": null,
    "created_at": "2026-06-26T14:30:00+00:00",
    "valid_until": "2026-12-31T23:59:59+00:00",
    "redeemed_at": null
  }
}
```

---

## 2. Orders

**Prefix:** `/api/orders`

---

### POST `/create`
Create a standalone order for an existing client.

**Request**
```json
{
  "client_id": "clients_abc123",
  "delivery_method": "Delivery",
  "delivery_date": "2026-06-01",
  "delivery_note": "Leave at door",
  "delivery_address": {
    "civic_number": "152",
    "street_name": "Arlington Cres",
    "town": "Saint John",
    "province": "NB",
    "postal_code": "E2K 0G2",
    "country": "Canada",
    "latitude": "45.2697",
    "longitude": "-66.0623",
    "geocode_source": "payload"
  },
  "order_status": "Draft",
  "orderItems": [
    { "item_id": "items_abc", "option_id": "itemoptions_xyz", "quantity": 2, "price": 150 },
    { "item_id": "tip", "quantity": 1, "price": 10.00, "option_id": "10%" }
  ],
  "discount_ids": ["discounts_abc"]
}
```

**Delivery address geocoding rules (applied in order):**
1. `latitude` + `longitude` present in payload → used as-is, `geocode_source` set to `"payload"`. No API call made.
2. No coords in payload → address is geocoded automatically via Nominatim. `geocode_source` set to `"nominatim"`.
3. Geocoding fails → address stored without coords, delivery charge falls back to the tenant's flat `delivery.default_price` setting. Order is not blocked.

**Notes:**
- `delivery_method`: any string. Only the exact value `"Delivery"` (case-insensitive match) triggers delivery pricing. All other values (e.g. `"Pickup - Area 506 — Saint John"`) are treated as pickup.
- For delivery orders, `delivery_address` is required and must include: `civic_number`, `street_name`, `town`, `province`, `postal_code`, `country`.
- `latitude`, `longitude`, `geocode_source` are optional in the request — omit them to let the server geocode.
- `order_status` defaults to `"Draft"` if omitted.
- `is_taxable` is **not** accepted on `orderItems` in create/preorder — it is resolved from the item master automatically.
- **Tip sentinel:** send `{ "item_id": "tip", "quantity": 1, "price": <amount> }` to add a tip. No catalogue entry is required. Taxability is controlled server-side via the `TIP_TAXABLE` env var (default `false`). No `option_id` needed.
- **`discount_ids`** — optional array, max **one** entry. Pass `["discounts_abc"]` to apply a discount, `[]` to apply none. Backend validates the discount exists and `is_active` (status = `active` and within `start_datetime`/`end_datetime`). Returns `422` if more than one ID is sent or the discount is inactive/expired. How the discount is applied depends on `scope` — see §6 Discounts for scope semantics. Scope mismatch is a silent no-op — the ID is stored but no line is discounted.

**Response `201`**
```json
{ "message": "Order created successfully", "data": { /* Order object */, "access_token": "xyz789..." } }
```
`access_token` is shown **once**, here only — it is never returned again by any other
endpoint (only its SHA-256 hash is stored). The caller (sw-ecom-lambda) must persist it
and send it back as `X-Order-Token` on subsequent order/invoice/payment calls made with
the ecom API key. See top-of-document Auth section.

---

### GET `/full/<order_id>`
Get an order with full detail: client, enriched items, summary, invoices, payments.

**Requires `X-Order-Token` when called with the ecom key** (admin key exempt) — `403` if
missing/mismatched. Also accepts the derived, read-only order-view link token minted by
`GET /<order_id>/link-token` (see below) — read endpoints only, never a substitute for
`access_token` on write endpoints.

**Response `200`**
```json
{
  "message": "Full order retrieved successfully",
  "data": {
    "order": { /* Order object */ },
    "client": { /* Client object */ },
    "items": [ /* Enriched item lines — see Order Summary schema */ ],
    "invoices": [ /* Invoice objects or null */ ],
    "payments": [ /* Payment objects */ ],
    "summary": {
      "pre_discount_total": "400.00",
      "discounted_subtotal": "380.00",
      "discount_total": "20.00",
      "taxable_subtotal": "280.00",
      "non_taxable_subtotal": "100.00",
      "tax": "42.00",
      "total_before_charge": "422.00",
      "charge_type": "CREDIT_CARD",
      "charge_amount": "12.66",
      "tip_amount": "10.00",
      "tip_tax": "0.00",
      "total_before_tip": "390.00",
      "total_after_charge": "434.66",
      "payment_total": "0.00",
      "balance_due": "434.66"
    }
  }
}
```

---

### GET `/id/<order_id>`
Get raw order object.

**Requires `X-Order-Token` when called with the ecom key** (admin key exempt) — `403` if
missing/mismatched. Also accepts the derived order-view link token (see
`GET /<order_id>/link-token` below).

**Response `200`**
```json
{ "message": "Order retrieved", "data": { /* Order object */ } }
```

---

### GET `/<order_id>/link-token?exp=<unix_ts>&scope=<read|pay|full>`

Mints a derived, **scoped** order-view link token for the order — a second, mailable
form of `X-Order-Token` for orders that never had a real `access_token` issued (e.g.
admin-created Draft orders), used by `sw-admin-console`'s "Send by Email" invoice action.
Overwrites/supersedes any previously issued token for this order **regardless of its
scope** — only the most recently minted token is ever valid; re-minting immediately
retires the previous one even if its own `exp` hasn't passed. The token is revoked
(nulled) the instant the order is canceled. See `sw-db-lambda`'s `CLAUDE.md` →
"Order Access Control" for the full design.

**Auth:** admin key only. `403` for the ecom key (this route accepts no `X-Order-Token` at
all — the admin-key check is the only gate).

**Query params:**

| Param | Required | Notes |
|---|---|---|
| `exp` | ✅ | Unix timestamp (seconds). Must be in the future and within the configured max order-link TTL (default 7 days). |
| `scope` | — | `read` (default if omitted), `pay`, or `full`. Any other value → `400` — not silently downgraded, since there's no capability to grant otherwise. `full` implies `pay` implies `read`. |

**Response `200`**
```json
{ "message": "Order-view link token issued", "data": { "order_link_token": "1799999999.pay.9f2c...e1" } }
```

**Response `400`** — `exp` missing/non-numeric or out of the allowed range, or `scope` not one of `read`/`pay`/`full`.
**Response `404`** — order not found.
**Response `500`** — `ORDER_LINK_TOKEN_SECRET` not configured server-side.

**Accepted on:** `GET /orders/full/<order_id>`, `GET /orders/id/<order_id>`,
`GET /invoices/id/<invoice_id>`, `GET /payments/order/<order_id>` — any scope satisfies
these. **`POST /payments/create`** and **`PUT /orders/update/<order_id>/tip`** accept this
token when its scope is `pay` or better (`full` also satisfies), and — for
`POST /payments/create` only — when `payment_source` in the request body is `Helcim` or
`Square` (`payment_method` is then silently forced to `Online` server-side). **`PUT
/orders/update/<order_id>/items`** accepts this token only when its scope is `full`
specifically — a `pay`-scope token does **not** satisfy it, the one exception to "higher
scope always works." **Never** accepted, at any scope, on the general
`PUT /orders/update/<order_id>` endpoint, `POST /invoices/create`, or
`POST /notifications/order-confirmation` — those always require the real `access_token`.
See §2's `PUT .../items` and `PUT .../tip` entries below for full detail.

---

### PUT `/update/<order_id>`
Update a Draft order. Returns the full order payload (same as `/full/<order_id>`).

Only Draft orders can be updated.

**Requires `X-Order-Token` when called with the ecom key** (admin key exempt) — `403` if
missing/mismatched.

**Request**
```json
{
  "orderItems": [
    { "item_id": "items_abc", "option_id": "itemoptions_xyz", "quantity": 1, "price": 150 }
  ],
  "delivery_method": "Delivery",
  "delivery_date": "2026-06-01",
  "delivery_note": "Ring bell",
  "delivery_address": {
    "civic_number": "152",
    "street_name": "Arlington Cres",
    "town": "Saint John",
    "province": "NB",
    "postal_code": "E2K 0G2",
    "country": "Canada",
    "latitude": "45.2697",
    "longitude": "-66.0623",
    "geocode_source": "payload"
  }
}
```

**Delivery address geocoding rules on update (applied in order):**
1. `latitude` + `longitude` present in payload → used as-is, `geocode_source: "payload"`. No API call.
2. No coords in payload + address fields changed vs stored → geocoded automatically. `geocode_source: "nominatim"`.
3. No coords in payload + address fields unchanged → existing coords carried forward. No API call.
4. No coords in payload + no existing coords → geocoded automatically.
5. Geocoding fails → address stored without coords, delivery falls back to the tenant's flat `delivery.default_price` setting.
6. Pickup order → no geocoding regardless of payload.

**Notes:**
- `latitude`, `longitude`, `geocode_source` are optional — omit them to let the server decide.
- `orderItems` is required and replaces the entire item list.
- **Tip sentinel:** include `{ "item_id": "tip", "quantity": 1, "price": <amount> }` in `orderItems` to add or update a tip. Omit it to remove the tip.
- **`discount_ids`** — optional key. Three behaviours:

  | Sent | Effect |
  |---|---|
  | `"discount_ids": ["discounts_abc"]` | Apply (or replace) the discount |
  | `"discount_ids": []` | Remove any existing discount |
  | _(key absent)_ | Existing discount left unchanged |

  Max one entry — returns `422` if more than one ID is passed. Backend validates the discount exists and `is_active`. Scope mismatch is a silent no-op — ID stored, no line discounted.

**Response `200`**  
Same shape as `GET /full/<order_id>`.

---

### DELETE `/cancel/<order_id>`
Cancel an order (soft cancel — sets status to `Canceled`).

**Response `200`**
```json
{ "message": "Order cancel", "data": { "order_id": "orders_abc" } }
```

---

### PATCH `/status/<order_id>`
Force-set order status. Valid values defined in `OrderStatus`.

**Request**
```json
{ "status": "Confirmed" }
```

**Valid statuses (wire values — spaced, not PascalCase):** `Draft` · `Placed` · `Confirmed` · `Deposit Received` · `Payment Received` · `In Preparation` · `Ready for pick-up` · `Ready for delivery` · `In Transit` · `Delivered` · `Completed` · `Canceled`

`Delivered` and `Completed` are both terminal statuses: `Delivered` is reached only from `In Transit` (delivery flow); `Completed` is reached only from `Ready for pick-up` (pickup flow) and means the customer has picked up the order. They are never both applicable to the same order.

> The backend stores and returns human-readable spaced strings. The PascalCase names (e.g. `PaymentReceived`) are enum identifiers used in backend source only — never send them over the wire.

**Response `200`**
```json
{ "message": "Order status updated", "data": { "order_id": "...", "status": "Confirmed" } }
```

> **Deposit Received blocking:** Orders in `Deposit Received` status cannot transition to any status other than `In Preparation` until the invoice is fully paid (`balance_due = 0`). `In Preparation` is exempt — it may be entered on any partial balance (the BFF enforces its own minimum-deposit gate before calling this endpoint). Attempting any other transition from `Deposit Received` with an outstanding balance returns `400`: "Cannot advance from Deposit Received. Order has outstanding balance of $X.XX. Payment must be completed first."

---

### PATCH `/<order_id>/partial-payment`
Toggle the `allow_partial_payment` flag on an order.

**Request**
```json
{ "allow_partial_payment": true }
```

**Guard:** Only settable while the order is in `Draft` or `Payment Received` status. Returns `400` if attempted on orders in other statuses.

**Response `200`**
```json
{ "message": "Partial payment flag set to true", "data": { /* Order object */ } }
```

**Response `400`**
```json
{ "message": "Cannot modify partial payment flag in Confirmed status. Only settable while Draft or Payment Received." }
```

---

### GET `/next_statuses/<order_id>`
Get the list of valid next statuses from the current status.

**Response `200`**
```json
{ "message": "Next statuses retrieved", "data": ["In Preparation", "Canceled"] }
```

---

### GET `/can_update_items/<order_id>`
Check whether items can still be modified.

**Response `200`**
```json
{ "message": "Can update items", "data": { "can_update": true } }
```

---

### GET `/can_cancel/<order_id>`
Check whether the order can be canceled.

**Response `200`**
```json
{ "message": "Can cancel order", "data": { "can_cancel": true } }
```

---

### PUT `/update/<order_id>/items`

Item add/remove/quantity/product changes, pickup↔delivery switching, and promo-code
entry on a Draft order — an explicit field allowlist, not a full order update (contrast
with the general `PUT /update/<order_id>` above).

**Auth:** admin key (unchanged — this is `sw-admin-console`'s existing item-edit call
site) **or** ecom key + `X-Order-Token` carrying a **`full`-scope** derived order-view
link token (new — a `pay`-scope token is not sufficient here, see §2's mint-endpoint
entry). `403` if neither.

**Request** — every key optional except that at least one should be present; any key
outside this list is rejected with `400`, not silently ignored:
```json
{
  "orderItems": [
    { "item_id": "items_abc", "option_id": "itemoptions_xyz", "quantity": 2 }
  ],
  "delivery_method": "Delivery",
  "delivery_date": "2026-06-01",
  "delivery_note": "Ring bell",
  "delivery_address": { "civic_number": "152", "street_name": "Arlington Cres", "town": "Saint John", "province": "NB", "postal_code": "E2K 0G2", "country": "Canada" },
  "discount_ids": ["discounts_xyz"]
}
```

| Field | Notes |
|---|---|
| `orderItems` | Same shape as the general update endpoint. `price` in the payload is **ignored** — always re-derived server-side from the item/option catalogue, for every caller including the admin key. A `tip`-sentinel line (`item_id: "tip"`) is rejected (`400`) — tip only ever goes through `PUT .../tip` below, even for the admin key. **Note:** although `orderItems` replaces the item list wholesale, any tip line already on the order is preserved automatically across the replace — since the caller can never include one in this payload, there'd be no way to "resend" it otherwise. |
| `delivery_method` / `delivery_date` / `delivery_address` / `delivery_note` | Same semantics as the general update endpoint. |
| `discount_ids` | Promo-code entry. Present+non-empty replaces the current discount, present+empty clears it, absent leaves it unchanged. Same validation as `POST /orders/create`: max one entry (`422`), must exist (`404`), must be `is_active` (`422`). Resolve a code to an id first via `GET /api/discounts/lookup?code=<str>` — this endpoint doesn't accept a raw code. |

**Response `200`**
```json
{
  "message": "Order updated successfully",
  "data": {
    "order_id": "orders_abc",
    "order_total": "434.66",
    "balance_due": "434.66",
    "orderItems": [ /* OrderItem objects */ ],
    "discount_ids": ["discounts_xyz"],
    "delivery_method": "Delivery",
    "delivery_date": "2026-06-01",
    "summary": {
      "pre_discount_total": "450.00",
      "discounted_subtotal": "400.00",
      "discount_total": "50.00",
      "tax": "34.66",
      "total_before_charge": "434.66",
      "total_after_charge": "434.66",
      "balance_due": "434.66"
    }
  }
}
```

**Response `400`** — malformed payload, unsupported field, or a `tip`/admin-only-discount-sentinel line in `orderItems`.
**Response `403`** — auth failed (wrong/no key, missing/invalid/wrong-scope token).
**Response `404`** — order, or a referenced `discount_id`, not found.
**Response `409`** — order is no longer in `Draft` status; can't be changed online.
**Response `422`** — item/option validation failure, or discount validation failure (too many ids, inactive/expired).

If an invoice already exists for the order, it's resynced automatically in the same call
— no separate `/resync` call needed.

---

### PUT `/update/<order_id>/tip`

Sets or clears the tip line on a Draft order. Deliberately narrow — no `orderItems`
array at all, so a `pay`-scope caller can never smuggle a real item change in under
cover of a tip update.

**Auth:** admin key **or** ecom key + `X-Order-Token` carrying a `pay`-scope (or
`full`-scope, which also satisfies) derived order-view link token. `403` if neither.

**Request**
```json
{ "tip_amount": 12.50 }
```

`tip_amount` must be a non-negative number. `0` removes the tip line entirely; any
positive value replaces whatever tip line already existed. `order_id` is also
tolerated (not required) in the body, same reasoning as `PUT .../items` — it's ignored
in favor of the URL param.

**Response `200`**
```json
{ "message": "Tip updated", "data": { "order_id": "orders_abc", "order_total": "447.16", "balance_due": "447.16", "tip_amount": "12.50" } }
```

**Response `400`** — missing/non-numeric/negative `tip_amount`, or an unsupported field.
**Response `403`** — auth failed.
**Response `404`** — order not found.
**Response `409`** — order is no longer in `Draft` status.

Same invoice-resync behavior as `PUT .../items` above.

---

### PUT `/update/<order_id>/address`
Replace the delivery address on a Draft order.

**Request**
```json
{
  "delivery_address": {
    "civic_number": "85",
    "street_name": "Water St",
    "town": "Saint John",
    "province": "NB",
    "postal_code": "E2L 5G1",
    "country": "Canada"
  }
}
```

**Response `200`**
```json
{ "message": "Order address updated", "data": { /* Order object */ } }
```

---

### GET `/items/<order_id>`
Get items attached to an order.

**Response `200`**
```json
{ "message": "Order items retrieved", "data": [ /* Item objects */ ] }
```

---

### GET `/address/<order_id>`
Get the delivery address for an order.

**Response `200`**
```json
{ "message": "Order address retrieved", "data": { /* Address object */ } }
```

---

### GET `/list`
List all orders. Supports pagination and optional date / source / search filters.

**Query params:**

| Param | Description |
|---|---|
| `limit` | Items per page (default `20`, max `100`) |
| `cursor` | Pagination cursor from previous response |
| `from` | `YYYY-MM-DD` — include orders with `created_at ≥` this date (inclusive) |
| `to` | `YYYY-MM-DD` — include orders with `created_at ≤` this date (inclusive) |
| `delivery_date_from` | `YYYY-MM-DD` — include orders with `delivery_date ≥` this date (inclusive). Independent of `from`/`to`. Orders with no `delivery_date` are excluded when this or `delivery_date_to` is set. |
| `delivery_date_to` | `YYYY-MM-DD` — include orders with `delivery_date ≤` this date (inclusive). Same None-exclusion as above. |
| `source` | `"ecommerce"` or `"in-store"` — filter by order origin |
| `q` | Case-insensitive substring search across `order_id`, `order_number`, and client full name |
| `status` | Exact match on order status (e.g. `In Preparation`, `Delivered`) |
| `delivery_method` | `Delivery` — exact match (case-insensitive) on `Order.delivery_method`. `Pickup` — prefix match (case-insensitive), matches any pickup location string (e.g. `"Pickup - Boyce Farmers Market — Fredericton"`). No other values supported. Omit for all methods. |
| `sort` | `delivery_date` — sort results by delivery date before pagination. Orders with no `delivery_date` sort last regardless of `order`. Any other/omitted value = unsorted (natural scan order). |
| `order` | `asc` (default) or `desc` — sort direction, only applies when `sort` is set |

**Response `200`**
```json
{
  "message": "Orders retrieved",
  "data": [ /* Order objects */ ],
  "pagination": { /* see Pagination section */ }
}
```

---

### GET `/list/client/<client_id>`
List all orders for a client. Supports pagination and optional date / source filters.

**Query params:** same as `GET /list` above (`limit`, `cursor`, `from`, `to`, `source`)

**Response `200`**
```json
{
  "message": "Orders retrieved",
  "data": [ /* Order objects */ ],
  "pagination": { /* see Pagination section */ }
}
```

---

### GET `/list/<status>`
List all orders by status. Supports pagination and optional date / source filters.

**Query params:** same as `GET /list` above (`limit`, `cursor`, `from`, `to`, `source`)

**Response `200`**
```json
{
  "message": "Orders retrieved",
  "data": [ /* Order objects */ ],
  "pagination": { /* see Pagination section */ }
}
```

---

### GET `/count/<client_id>/<status>`
Count orders for a client filtered by status.

**Response `200`**
```json
{ "message": "Order count retrieved", "data": { "count": 3 } }
```

---

### GET `/overview`
Aggregate overview of all orders.

**Response `200`**
```json
{
  "message": "Orders overview retrieved",
  "data": {
    "total_orders": 120,
    "total_items": 450,
    "total_value": 18500.00,
    "status_counts": { "Draft": 10, "Delivered": 80 }
  }
}
```

---

### PATCH `/<order_id>/override-status`
Force-set any order status, bypassing normal workflow rules. Admin use only.

**Request**
```json
{ "override_status": "Delivered" }
```

**Response `200`**
```json
{ "message": "Order status overridden", "data": { "order_id": "orders_abc", "status": "Delivered" } }
```

---

### PUT `/<order_id>/override-items`
Replace the item list on any order regardless of status. Blocked once `Payment Received`. Admin use only.

**Request**
```json
{ "items": [ /* OrderItem objects */ ] }
```

**Response `200`**
```json
{ "message": "Order items overridden", "data": { /* Order object */ } }
```

---

### PUT `/<order_id>/override-address`
Replace the delivery address on any order regardless of status. Blocked once `Payment Received`. Admin use only.

**Request**
```json
{
  "delivery_address": {
    "id": "addr_abc",
    "civic_number": "152",
    "street_name": "Arlington Cres",
    "town": "Saint John",
    "province": "NB",
    "postal_code": "E2K 0G2",
    "special_note": ""
  }
}
```

**Response `200`**
```json
{ "message": "Order address overridden", "data": { /* Order object */ } }
```

---

## 3. Preorders

**Prefix:** `/api/preorders`

Creates a client and an order in a single atomic call. If `client.client_id` is provided, the existing client is used and **no new client record is created**.

---

### POST `/create`
Create a client + order together.

**Option A — new client (no `client_id`)**
```json
{
  "client": {
    "first_name": "Yassir",
    "last_name": "Abdullah",
    "email": "y@example.com",
    "phone_number": "5068983012",
    "billing_same_as_delivery": "on",
    "client_type": "individual",
    "status": "active",
    "notes": "",
    "billing_address": {
      "civic_number": "85",
      "street_name": "Water St",
      "town": "Saint John",
      "province": "NB",
      "postal_code": "E2L 5G1",
      "country": "Canada"
    }
  },
  "order": {
    "delivery_method": "Pickup - Area 506 — Saint John",
    "delivery_date": "2026-05-21",
    "delivery_address": {
      "civic_number": "85",
      "street_name": "Water St",
      "town": "Saint John",
      "province": "NB",
      "postal_code": "E2L 5G1",
      "country": "Canada",
      "latitude": "45.2697",
      "longitude": "-66.0623",
      "geocode_source": "payload"
    },
    "delivery_note": "No nuts please",
    "order_status": "Draft",
    "orderItems": [
      { "item_id": "items_f9ab98", "option_id": "itemoptions_0e3a1b", "quantity": 2, "price": 150 }
    ],
    "order_total": 300
  }
}
```

**Option B — existing client (pass `client_id`)**
```json
{
  "client": { "client_id": "clients_abc" },
  "order": { /* same order object as above */ }
}
```
When `client_id` is present in the `client` block, all other client fields are ignored and no new record is created. Returns `404` if the client ID does not exist.

**Notes:**
- `delivery_method` for pickup locations typically includes the market name (e.g. `"Pickup - Area 506 — Saint John"`). Pass the exact string from the market's `name` field.
- `latitude`, `longitude`, `geocode_source` are optional — same geocoding rules as `/api/orders/create` apply.
- `is_taxable` must **not** be sent on `orderItems` — it is resolved automatically from the item master record.
- **Tip sentinel:** same as orders — include `{ "item_id": "tip", "quantity": 1, "price": <amount> }` in `orderItems` to add a tip.
- `suppress_confirmation` (optional bool, top-level of the request body, default `false`) — when `true`, skips sending the order-confirmation email at creation time. Use this for flows that pre-create a scratch/draft order before the customer has actually confirmed it (e.g. a clone/reorder flow) — call `POST /api/notifications/order-confirmation` explicitly once the customer confirms.

**Response `201`**
```json
{
  "message": "client and order record successfully created",
  "data": {
    "order": { /* Order object */ },
    "client": { /* Client object */ },
    "items": [ /* Enriched item lines */ ],
    "invoice": null,
    "notification": { "success": true, "email": "y@example.com" },
    "access_token": "xyz789..."
  }
}
```
`access_token` is shown **once**, same as `POST /api/orders/create` — the caller must
persist it and send it back as `X-Order-Token` on subsequent calls for this order. See
top-of-document Auth section.

`notification` reports the outcome of the fire-and-forget confirmation email — it never
affects the `201` status. Shapes: `{"success": true, "email": "..."}`,
`{"success": false, "error": "..."}`, or, when `suppress_confirmation: true` was passed,
`{"success": false, "skipped": true, "reason": "suppressed"}`.

---

## 4. Items

**Prefix:** `/api/items`

---

### POST `/create`
Create one or more items. Accepts a single object or an array.

**Request**
```json
{
  "name": "Vanilla Cake",
  "description": "Classic vanilla",
  "price": 45.00,
  "category_id": "categories_abc",
  "is_taxable": true,
  "is_front_visible": true,
  "status": "active",
  "options": [
    { "name": "6 inch", "price": 45.00, "price_range": "45-65", "status": "active", "capacity": 6 }
  ],
  "customization_groups": [
    {
      "name": "Flavor Selection",
      "type": "slot_fill",
      "is_required": true,
      "min_quantity_per_choice": 1,
      "max_quantity_per_choice": null,
      "sort_order": 0,
      "choices": [
        { "name": "Madagascar Vanilla", "price_modifier": "0.00", "sort_order": 0 },
        { "name": "Strawberry & Cream", "price_modifier": "0.00", "sort_order": 1 }
      ]
    }
  ]
}
```

`customization_groups` is optional. When included, groups and their choices are persisted as part of the item in the same write — no separate call to `POST /<item_id>/customization-groups` is needed.

| Field | Default | Notes |
|---|---|---|
| `is_front_visible` | `true` | When `false`, the item is excluded from front-end listing endpoints when `?front_visible=true` is used |
| `customization_groups` | `[]` | Inline customization groups with nested choices; each group and choice follows the same schema as the standalone customization endpoints |
| `sort_order` | append-to-end | Nullable integer controlling display order within `category_id`. If omitted, defaults to `max(sort_order among items in the same category_id) + 1` (`0` if the category has none yet) — never `0` outright, so a new item never jumps to the front of its category. |

**Response `201`**
```json
{ "message": "Item created successfully", "data": { /* Item object */ } }
```
`sku` is optional: an item without one is simply not in the SKU index. (Until 7.7 this endpoint answered `{"type", "message", "result"}`.)

---

### GET `/id/<item_id>`
Get item by ID.

**Response `200`**
```json
{ "message": "...", "data": { /* Item object */ } }
```

---

### GET `/sku/<sku>`
Get item by SKU.

---

### GET `/list`
List all items. Supports pagination, search, and optional front-visibility filter. Always sorted ascending by `sort_order`, with name-alpha as the tiebreak when `sort_order` is `null`/equal (`null` rows sort after any row with an explicit value).

**Query params:**

| Param | Description |
|---|---|
| `limit` | Items per page (default `20`, max `100`) |
| `cursor` | Pagination cursor from previous response |
| `front_visible` | `true` — only items visible on front end · `false` — only hidden items · omit — no filter (all items) |
| `q` | Case-insensitive substring search across `name` and `sku` |
| `status` | Exact match on `status` (e.g. `active`, `inactive`) |

**Response `200`**
```json
{
  "message": "Items retrieved successfully",
  "data": [ /* Item objects */ ],
  "pagination": { /* see Pagination section */ }
}
```

---

### GET `/list/available`
List active/available items only. Supports pagination and optional front-visibility filter.

**Query params:**

| Param | Description |
|---|---|
| `limit` | Items per page (default `20`, max `100`) |
| `cursor` | Pagination cursor from previous response |
| `front_visible` | `true` / `false` / omit — same as `GET /list` |

**Response `200`**
```json
{
  "message": "Available items retrieved successfully",
  "data": [ /* Item objects with status=active */ ],
  "pagination": { /* see Pagination section */ }
}
```

---

### GET `/list/category/<category_id>`
List items by category ID (or category name as fallback). Supports pagination and optional front-visibility filter. Always sorted ascending by `sort_order`, with name-alpha as the tiebreak when `sort_order` is `null`/equal — `sort_order` is only meaningful within one category, so this is the primary endpoint for reading a category's staff-defined item order.

**Query params:**

| Param | Description |
|---|---|
| `limit` | Items per page (default `20`, max `100`) |
| `cursor` | Pagination cursor from previous response |
| `front_visible` | `true` / `false` / omit — same as `GET /list` |

**Response `200`**
```json
{
  "message": "Items retrieved successfully",
  "data": [ /* Item objects */ ],
  "pagination": { /* see Pagination section */ }
}
```

---

### GET `/search?q=<query>`
Full-text search on item name/description.

---

### PUT `/update/<item_id>`
Update item fields.

**Request** — send only fields to change:
```json
{ "price": 50.00, "description": "Updated description", "is_front_visible": false }
```

`is_taxable` and `is_front_visible` are automatically normalized — `"true"`, `true`, `"false"`, `false` are all accepted.

---

### PUT `/update/<item_id>/<status>`
Update item status directly via URL.

**Valid statuses:** `active` · `inactive` · `deleted`

---

### PUT `/update/category`
Batch-assign items to a category.

**Request**
```json
{ "item_ids": ["items_abc", "items_def"], "category_id": "categories_xyz" }
```

---

### POST `/create-item-option`
Add options to an existing item. An omitted `sort_order` on a new option defaults to append-to-end (`max(sort_order among this item's other options) + 1`, `0` if none set yet) — scoped within this one `item_id`, same convention as `Item.sort_order`.

**Request**
```json
{
  "item_id": "items_abc",
  "options": [
    { "name": "8 inch", "price": 65.00, "price_range": "65-85", "status": "active", "sort_order": 0 }
  ]
}
```

---

### PUT `/update-item-option/<item_id>`
Replace or update options on an item. Include `option_id` to update an existing option (all other fields on that entry are applied; `sort_order` is untouched if omitted); omit it to create a new option, which gets the same append-to-end `sort_order` default as `POST /create-item-option` if not provided.

**Request**
```json
{
  "options": [
    { "option_id": "itemoptions_xyz", "name": "8 inch", "price": 70.00, "price_range": "70-90", "status": "active", "sort_order": 0 }
  ]
}
```

---

### PUT `/deactivate/<item_id>/option/<option_id>`
Deactivate a single option.

---

### POST `/create-item-size` / PUT `/update-item-size/<item_id>` / PUT `/deactivate/<item_id>/size/<size_id>`
Same pattern as options, applied to sizes.

**Size object:**
```json
{ "size_id": "...", "name": "Large", "size": "10 inch", "price": 85.00 }
```

---

### POST `/create-item-image` / PUT `/update-item-image/<item_id>` / PUT `/deactivate/<item_id>/image/<image_id>`
Same pattern, applied to images.

**Image object:**
```json
{ "image_id": "...", "url": "https://...", "sort_order": 1 }
```

---

### PUT `/update-associated-item/<item_id>`
Add or remove associated/related items.

**Request**
```json
{ "associated_item_ids": ["items_abc"], "action": "add" }
```
`action`: `"add"` or `"remove"`

---

### DELETE `/delete/<item_id>`
Soft-delete an item.

---

### POST `/bulk-create`
Create multiple items in one request. Accepts a single object `{}` or an array `[{}, {}]`. Each entry follows the same schema as `POST /create`. `item_id` is auto-generated if omitted; `is_taxable` defaults to `true` if omitted.

**Request**
```json
[
  { "name": "Croissant", "price": "3.50", "category_id": "categories_abc", "is_taxable": true },
  { "name": "Éclair", "price": "4.00", "category_id": "categories_abc" }
]
```

**Response `201`**
```json
{
  "message": "2 item(s) created successfully",
  "data": {
    "created": [ /* Item objects */ ],
    "errors": []
  }
}
```

---

### PUT `/bulk-update`
Update multiple items in one request. Accepts a single object `{}` or an array `[{}, {}]`. Each entry must include `item_id`. Only provided fields are applied — this is the intended drag-and-drop reorder mechanism: send just `{item_id, sort_order}` pairs to reorder without touching any other field. Failed entries are collected in `errors[]` — the rest still succeed.

**Request**
```json
[
  { "item_id": "items_abc", "price": "4.00" },
  { "item_id": "items_def", "is_front_visible": false },
  { "item_id": "items_ghi", "sort_order": 0 },
  { "item_id": "items_jkl", "sort_order": 1 }
]
```

**Response `200`**
```json
{
  "message": "2 item(s) updated successfully",
  "data": {
    "updated": [ /* Item objects */ ],
    "errors": []
  }
}
```

---

### POST `/<item_id>/customization-groups`
Create a customization group (with optional initial choices) on an item.

**Request**
```json
{
  "name": "Flavor Selection",
  "type": "multi_select",
  "is_required": true,
  "min_quantity_per_choice": 1,
  "max_quantity_per_choice": null,
  "sort_order": 0,
  "choices": [
    { "name": "Madagascar Vanilla", "price_modifier": "0.00", "sort_order": 0 }
  ]
}
```

| Field | Default | Notes |
|---|---|---|
| `type` | `"slot_fill"` | `"slot_fill"` or `"multi_select"` |
| `is_required` | `true` | Customer must submit this group |
| `min_quantity_per_choice` | `1` | Min qty of the **same** choice (almost always `1`) |
| `max_quantity_per_choice` | `null` | Max qty of the **same** choice; `null` = no limit. Do **not** store box size ranges here — use `ItemOption.capacity` instead |

**Response `201`** — the created group object.

---

### GET `/<item_id>/customization-groups`
List all customization groups for an item. Groups are sorted ascending by `sort_order`, and each group's nested `choices` array is likewise sorted ascending by `sort_order`.

**Response `200`** — array of group objects.

---

### PUT `/<item_id>/customization-groups/<group_id>`
Update group metadata. `choices` cannot be updated via this endpoint — use the choices endpoints below.

---

### DELETE `/<item_id>/customization-groups/<group_id>`
Deactivate a group (`status → "inactive"`).

---

### POST `/<item_id>/customization-groups/<group_id>/choices`
Add one or more choices. Accepts a single object `{}` or an array `[{}, {}]`.

**Request**
```json
{ "name": "Strawberry & Cream", "price_modifier": "0.00", "sort_order": 1 }
```

**Response `201`** — the created choice object (or array if multiple).

---

### PUT `/<item_id>/customization-groups/<group_id>/choices/<choice_id>`
Update a choice. All fields except `choice_id` are mutable.

---

### DELETE `/<item_id>/customization-groups/<group_id>/choices/<choice_id>`
Deactivate a choice (`status → "inactive"`).

---

### PUT `/<item_id>/customization-groups/<group_id>/choices/bulk-update`
Upsert multiple choices in a single write. Accepts a single object `{}` or an array `[{}, {}]`.

- Entry with a matching `choice_id` → patched in-place.
- Entry with no `choice_id` or `choice_id = "new"` → new choice created (`name` required).
- Entry with an unrecognised `choice_id` → collected in `errors[]`; others still succeed.

One DynamoDB write at the end regardless of how many choices are touched.

**Request**
```json
[
  { "choice_id": "custchoices_abc", "name": "Madagascar Vanilla", "sort_order": 0 },
  { "name": "Hazelnut Praline", "price_modifier": "0.00", "sort_order": 1 }
]
```

**Response `200`**
```json
{
  "updated": [ { "choice_id": "custchoices_abc", "name": "Madagascar Vanilla", ... } ],
  "created": [ { "choice_id": "custchoices_xyz", "name": "Hazelnut Praline", ... } ],
  "errors":  []
}
```

---

### Customization validation rules (order create / update / preorder)

When an `orderItem` includes `customizations`, the server validates against the item master:

1. All required groups must be present.
2. Unknown or inactive groups/choices are rejected.
3. If `ItemOption.capacity` is set on the selected option, `sum(selection.quantity)` across all selections for that group must equal `capacity` exactly.
4. Each individual `selection.quantity` must be `>= 1`.
5. `min/max_quantity_per_choice` on the group constrains how many times the **same** choice can appear — it is **not** a group total.

**`orderItems` customizations payload shape:**
```json
{
  "item_id": "items_abc",
  "option_id": "itemoptions_xyz",
  "quantity": 1,
  "price": 18,
  "customizations": [
    {
      "customization_group_id": "custgroups_abc",
      "selections": [
        { "choice_id": "custchoices_xxx", "quantity": 2 },
        { "choice_id": "custchoices_yyy", "quantity": 4 }
      ]
    }
  ]
}
```

Customizations are **snapshotted** at order time — `choice_name` and `group_name` are frozen in the stored `OrderItem`. Price is resolved as `option.price + sum(choice.price_modifier × qty)`.

---

## 5. Categories

**Prefix:** `/api/categories`

---

### POST `/create`
**Request**
```json
{ "name": "Cakes", "description": "All cake types", "status": "active", "sort_order": 0 }
```

| Field | Default | Description |
|---|---|---|
| `sort_order` | append-to-end | Nullable integer controlling display order. If omitted, defaults to `max(sort_order across all categories) + 1` (`0` if none set yet) — never `0` outright, so a new category never jumps to the front of the list. |

---

### GET `/id/<category_id>` / GET `/name/<category_name>`
Get category by ID or name. Response includes `sort_order`.

---

### GET `/list`
List all categories. Supports pagination, search, and status filter. Always sorted ascending by `sort_order`, with name-alpha as the tiebreak when `sort_order` is `null`/equal (`null` rows sort after any row with an explicit value).

**Query params:**

| Param | Description |
|---|---|
| `limit` | Items per page (default `20`, max `100`) |
| `cursor` | Pagination cursor from previous response |
| `q` | Case-insensitive substring search across `name` and `description` |
| `status` | Exact match on status (e.g. `active`, `inactive`) |

**Response `200`**
```json
{
  "message": "Categories retrieved",
  "data": [ /* Category objects */ ],
  "pagination": { /* see Pagination section */ }
}
```

---

### GET `/list/status/<status>`
List categories by status. Supports pagination.

**Query params:** `?limit=20&cursor=<str>`

---

### GET `/list/category/<category_id>`
List items belonging to a category. Supports pagination (delegates to `/api/items/list/category/<category_id>`).

---

### PUT `/update/<category_id>`
Update category fields.

---

### PUT `/update/<category_id>/status/<status>`
Update category status via URL parameter.

---

### DELETE `/delete/<category_id>`
Soft-delete a category.

---

### POST `/bulk-create`
Create multiple categories in one request. Accepts a single object `{}` or an array `[{}, {}]`.

**Request**
```json
[
  { "name": "Pastries", "description": "Baked goods" },
  { "name": "Drinks", "description": "Hot and cold beverages" }
]
```

**Response `201`**
```json
{
  "message": "2 category/categories created successfully",
  "data": {
    "created": [ /* Category objects */ ],
    "errors": []
  }
}
```

---

### PUT `/bulk-update`
Update multiple categories. Each entry must include `category_id`. Only provided fields are applied — this is the intended drag-and-drop reorder mechanism: send just `{category_id, sort_order}` pairs to reorder without touching any other field. Failed entries appear in `errors[]`.

**Request**
```json
[
  { "category_id": "categories_abc", "name": "Viennoiserie" },
  { "category_id": "categories_def", "status": "inactive" },
  { "category_id": "categories_ghi", "sort_order": 0 },
  { "category_id": "categories_jkl", "sort_order": 1 }
]
```

**Response `200`**
```json
{
  "message": "2 category/categories updated successfully",
  "data": {
    "updated": [ /* Category objects */ ],
    "errors": []
  }
}
```

---

## 6. Discounts

**Prefix:** `/api/discounts`

---

### POST `/create`
**Request**
```json
{
  "name": "Summer Sale",
  "description": "10% off cakes",
  "scope": "item",
  "type": "percent",
  "percent": 10,
  "item_ids": ["items_abc"],
  "start_datetime": "2026-06-01T00:00:00",
  "end_datetime": "2026-08-31T23:59:59",
  "is_active": true
}
```

**`scope` values and how they apply:**

| `scope` | Applies to | Matching field |
|---|---|---|
| `order` | Every catalogue line (prorated by line subtotal / order subtotal) | — |
| `item` | Lines where `item_id` matches `discount.item_id` | `item_id` |
| `category` | Lines where `category_id` matches | `category_id` |
| `associated_items` | Lines whose `item_id` is in `discount.associated_item_ids` | `associated_item_ids[]` |

Tip and delivery lines are never discounted regardless of scope.

**`type` values:** `percent` · `fixed`  
**`discount_value`** — the discount magnitude. For `percent`, this is a percentage (e.g. `15` = 15%). For `fixed`, it is a flat dollar amount.  
**Code matching** — `GET /lookup?code=` performs a case-sensitive exact match against the stored code value.

---

### GET `/id/<discount_id>`
Get discount by ID.

---

### GET `/lookup?code=<str>`
Look up an active discount by its human-readable code.

**Query params:**

| Param | Required | Description |
|---|---|---|
| `code` | ✅ | Discount code string — case-sensitive, must match stored value exactly |

**Response `200`**
```json
{
  "message": "Discount found",
  "data": {
    "discount_id": "discounts_abc",
    "name": "Summer Sale",
    "code": "SUMMER10",
    "scope": "item",
    "type": "percent",
    "discount_value": "10",
    "item_id": "items_abc",
    "start_datetime": "2026-06-01T00:00:00",
    "end_datetime": "2026-08-31T23:59:59",
    "status": "active",
    "is_active": true
  }
}
```

**Errors:**
- `400` — `code` query param missing
- `404` — no discount with that code exists
- `410` — code found but discount is inactive or outside its valid date range

---

### GET `/list`
List all discounts. Supports pagination, search, status, and type filters.

**Query params:**

| Param | Description |
|---|---|
| `limit` | Items per page (default `20`, max `100`) |
| `cursor` | Pagination cursor from previous response |
| `q` | Case-insensitive substring search across `code` and `name` |
| `status` | Exact match on status (e.g. `active`, `inactive`) |
| `type` | Exact match on discount type (e.g. `percent`, `fixed`) |

**Response `200`**
```json
{
  "message": "All discounts retrieved successfully",
  "data": [ /* Discount objects */ ],
  "pagination": { /* see Pagination section */ }
}
```

---

### GET `/search?name=&status=&scope=`
Search discounts by query params.

---

### PUT `/update/<discount_id>`
Update discount fields.

---

### POST `/activate/<discount_id>` / POST `/deactivate/<discount_id>`
Toggle discount active state.

---

### DELETE `/delete/<discount_id>`
Delete a discount.

---

### POST `/bulk-create`
Create multiple discounts in one request. Accepts a single object `{}` or an array `[{}, {}]`. Each entry is validated for required fields and scope-specific fields (same rules as `POST /create`). Entries that fail validation are collected in `errors[]`; valid entries are saved.

**Request**
```json
[
  {
    "name": "Summer Sale", "description": "10% off all items",
    "scope": "order", "type": "percent", "discount_value": 10,
    "start_datetime": "2026-06-01T00:00:00", "end_datetime": "2026-08-31T23:59:59"
  },
  {
    "name": "Croissant Deal", "description": "$1 off croissants",
    "scope": "item", "item_id": "items_abc", "type": "fixed", "discount_value": 1,
    "start_datetime": "2026-06-01T00:00:00", "end_datetime": "2026-06-30T23:59:59"
  }
]
```

**Response `201`**
```json
{
  "message": "2 discount(s) created successfully",
  "data": {
    "created": [ /* Discount objects */ ],
    "errors": []
  }
}
```

---

### PUT `/bulk-update`
Update multiple discounts. Each entry must include `discount_id`. Failed entries appear in `errors[]`.

**Request**
```json
[
  { "discount_id": "discounts_abc", "discount_value": 15 },
  { "discount_id": "discounts_def", "end_datetime": "2026-09-30T23:59:59" }
]
```

**Response `200`**
```json
{
  "message": "2 discount(s) updated successfully",
  "data": {
    "updated": [ /* Discount objects */ ],
    "errors": []
  }
}
```

---

## 7. Payments

**Prefix:** `/api/payments`

---

### POST `/create`
Create a payment record. On success, the linked invoice is automatically marked `Paid` and the order status is updated to `Payment Received` — unless the order has already advanced past `Payment Received`, in which case the order status is left unchanged (see cascade table below).

**Requires `X-Order-Token` when called with the ecom key** (admin key exempt) — `403` if
missing/mismatched. Token is checked against `order_id`. **Also accepts the derived
order-view link token (§2, `GET /orders/<order_id>/link-token`) when its scope is `pay`**
— the only write endpoint that does. In that case, `payment_source` in the request body
**must** be `Helcim` or `Square` (`400` otherwise) and `payment_method` is silently forced
to `Online` server-side, regardless of what the body sends — the same restriction the
pay-link namespace (§16) already applies to its own mailed credential. A `read`-scope
token, or a `pay`-scope token combined with any other `payment_source`, both fail this
check.

**Request**
```json
{
  "order_id": "orders_abc",
  "invoice_id": "invoices_abc",
  "amount": 389.26,
  "sub_total": 350.00,
  "tax": 22.50,
  "discount": 0.00,
  "payment_method": "Online",
  "payment_type": "Credit Card",
  "payment_source": "Helcim",
  "charge_type": "CREDIT_CARD",
  "charge_amount": 16.76,
  "payment_stage": "Full",
  "transaction_number": "txn_48945781",
  "notes": "Helcim txn 48945781"
}
```

| Field | Required | Notes |
|---|---|---|
| `order_id` | ✅ | Must reference an existing order |
| `invoice_id` | ✅ | Invoice to mark as Paid |
| `amount` | ✅ | Total charged to customer (maps to `total` internally) |
| `sub_total` | — | Pre-tax, pre-charge subtotal |
| `tax` | — | Tax portion |
| `discount` | — | Discount applied |
| `payment_method` | — | `"Online"` or `"Offline"` |
| `payment_type` | — | What instrument was used — see valid values below |
| `payment_source` | — | Which gateway/channel processed the payment — see valid values below |
| `charge_type` | — | `"CREDIT_CARD"`, `"DEBIT"`, etc. |
| `charge_amount` | — | Surcharge amount (e.g. credit card fee) |
| `payment_stage` | — | `"Full"` · `"Partial"` · `"Refund"`. Defaults to `"Full"` |
| `transaction_number` | — | External transaction reference |
| `notes` | — | Free-text memo |

**Valid `payment_type` values:**

| Value | Description |
|---|---|
| `"Credit Card"` | Credit card (online or terminal) |
| `"Debit Card"` | Debit card |
| `"Square (in-person card)"` | Square terminal in-person card payment |
| `"Cash"` | Cash payment |
| `"E-Transfer"` | Interac e-Transfer |
| `"ACH"` | Bank ACH transfer |

**Valid `payment_source` values:**

| Value | Refund route |
|---|---|
| `"Helcim"` | Reverse via Helcim API using `transaction_number` |
| `"Square"` | Reverse via Square API |
| `"Cash"` | Manual in-store cash return |
| `"E-Transfer"` | Manual bank-side e-Transfer back to client |
| `"Internal"` | Internal adjustment (gift card, store credit, admin override) |

`payment_source` is optional on older records and may be `null`. When `null` on a refund, the reversal must be handled manually.

**Valid `payment_method` values:** `"Online"` · `"Offline"`

**Conditional cascade based on payment amount and `allow_partial_payment` flag:**

When a payment is created, the backend computes `new_balance_due = invoice.balance_due - payment.amount`, where `invoice.balance_due` is read from the single, authoritative computed value (the same one returned on `GET`) — not re-derived independently:

| Scenario | Invoice status | Order status | Payment stage | Behavior |
|---|---|---|---|---|
| `new_balance_due <= 0` (full payment) + order not yet past `Payment Received` | `"Paid"` | `"Payment Received"` | `"Full"` | Payment zeroes the balance. Invoice transitions to Paid. Order advances to Payment Received. |
| `new_balance_due <= 0` (full payment) + order already advanced past `Payment Received` (e.g. `In Preparation`, `Ready for pick-up`) | `"Paid"` | Unchanged | `"Full"` | Invoice still transitions to Paid. Order status is **not regressed** back to Payment Received — it stays wherever staff has already advanced it. |
| `new_balance_due > 0` + `allow_partial_payment = true` + order in [Draft, Placed, Confirmed] | `"Pending"` | `"Deposit Received"` | `"Partial"` | Partial payment accepted. Invoice stays Pending. Order enters Deposit Received (blocking further status advances until fully paid). |
| `new_balance_due > 0` + `allow_partial_payment = true` + order already advanced beyond [Draft, Placed, Confirmed] | `"Pending"` | Unchanged | `"Partial"` | Partial payment accepted. Order status does not regress; it stays in its current status. |
| `new_balance_due > 0` + `allow_partial_payment ≠ true` | — | — | — | **Payment rejected with `400`:** "This order does not allow partial payments. Payment amount must cover the full balance due." |

**`payment_stage` override:**
The server always recomputes and overrides `payment_stage` in the request. Client-submitted values are ignored — the backend determines the correct value based on whether the balance is zeroed.

**Side effects on success:**
- Invoice and order statuses updated as per the cascade table above.
- Internal notification email sent to the tenant's internal orders address (`email.orders_group` setting, else `store.email`) with full order, invoice, client, and payment details. This is fire-and-forget — a delivery failure does not affect the API response.

**Deposit Received blocking:**
Orders in `"Deposit Received"` status may advance to `"In Preparation"` on any partial balance. All other statuses (e.g. `"Ready for Pick-up"`, `"Delivered"`) remain blocked until the invoice is fully paid (`balance_due = 0`). A subsequent full payment automatically advances the order to `"Payment Received"`.

**Response `201`**
```json
{ "message": "payment record create successfully", "data": { /* Payment object */ } }
```

**Response `400` (validation error)**
```json
{ "message": "This order does not allow partial payments. Payment amount must cover the full balance due." }
```

**Response `409` (new in v5.2) — order/invoice not payable**
```json
{ "message": "This invoice is no longer payable" }
```
Returned when `order.status == "Canceled"` or `invoice.status` is
`"Cancelled"`, `"Refunded"`, or `"Credited"`.

**Response `409` — duplicate transaction**
```json
{
  "message": "A payment with this transaction number already exists",
  "code": "duplicate_transaction",
  "payment_id": "payments_a1b2c3"
}
```
Returned when a non-refund, `Completed` payment already exists with the
same `transaction_number`. For `payment_source` `Helcim` or `Square` (v6.0)
the rejection is also atomic across simultaneous requests and permanent: the
number cannot be recorded again after that payment is refunded or canceled.

- `code` (v6.0) — always `"duplicate_transaction"`. The other `409`s carry no
  `code`; branch on this rather than on `message`.
- `payment_id` (v6.0, optional) — present only when the recorded payment
  belongs to this request's order.
- The payment being recorded does not mean the invoice/order statuses were
  updated: if that step failed, the original request got a `500` and staff
  repair the statuses.

---

### GET `/list`
List payments. Supports standard v1.3 cursor-based pagination.

**Query params:**

| Param | Description |
|---|---|
| `limit` | Items per page (default `20`, max `100`) |
| `cursor` | Pagination cursor from previous response |
| `order_id` | Filter by order ID |
| `status` | Filter by payment status |

**Response `200`**
```json
{
  "message": "Payments retrieved successfully",
  "data": [ /* Payment objects */ ],
  "pagination": { /* see Pagination section */ }
}
```

---

### GET `/id/<payment_id>`
Get payment by ID.

**Response `200`**
```json
{ "message": "payment record retrieved successfully", "data": { /* Payment object */ } }
```

---

### GET `/order/<order_id>`
Get all payments for an order (non-paginated convenience endpoint).

**Requires `X-Order-Token` when called with the ecom key** (admin key exempt) — `403` if
missing/mismatched. Also accepts the derived order-view link token (see
`GET /api/orders/<order_id>/link-token`).

**Response `200`**
```json
{ "message": "payment record retrieved successfully", "data": [ /* Payment objects */ ] }
```

---

### DELETE `/refund/<payment_id>`
Create a **full** refund against an existing payment.

> **Full refund only.** Partial refunds are not supported.

**Order status gate** — the refund is rejected unless the linked order is in one of:
- `Payment Received`
- `Delivered`
- `Completed`

All other statuses return `400`.

**Optional request body:**
```json
{ "reason": "Customer requested cancellation" }
```

| Field | Required | Notes |
|---|---|---|
| `reason` | — | Free-text reason. Appended to the refund record's `notes` field. |

**Refund amount**

`refund_amount = total_before_charge` — the charge fee (credit card surcharge etc.) is **non-refundable** and is never included. The refund payment record carries a negative `total` equal to this amount.

**Automatic cascades on success:**

| Record | Before | After |
|---|---|---|
| Original payment | `Completed` | `Refunded` |
| Invoice | `Paid` | `Refunded` |
| Order | `Payment Received`, `Delivered`, or `Completed` | `Canceled` |

**Error cases:**
- `404` — payment not found
- `404` — linked order not found
- `400` — payment already refunded
- `400` — order status not in allowed refund statuses

**Response `201`**
```json
{
  "message": "Refund processed successfully",
  "data": {
    "refund_payment": { /* Payment object — the new refund record */ },
    "refund_amount": "172.50",
    "charge_amount_retained": "7.76",
    "payment_source": "Helcim",
    "order_status": "Canceled",
    "invoice_status": "Refunded"
  }
}
```

`payment_source` in the response is the source carried from the original payment. Callers use this to determine which system to trigger the actual reversal on (Helcim API, Square API, or a manual process). `null` means the source was not recorded — route to manual review.

---

### POST `/refund/manual/<payment_id>`
Record a **manual refund** for payments processed outside a gateway API (Cash, Square in-person, E-Transfer, Internal store credit). No money movement is performed — this is a DB-only state update. Staff handle the physical reversal offline.

`payment_id` in the path is the **original (parent) payment ID**.

**Allowed `payment_source` values for this endpoint:** `Cash` · `Square` · `E-Transfer` · `Internal`  
(`Helcim` is not accepted here — use the gateway-side refund flow instead.)

**Request**
```json
{
  "payment_source": "Cash",
  "reason":         "order error",
  "manual_ref":     "cash-12345"
}
```

| Field | Required | Notes |
|---|---|---|
| `payment_source` | ✅ | Must be one of the allowed manual sources above |
| `reason` | — | Free-text reason. Appended to the refund record's `notes`. |
| `manual_ref` | — | Reference number for the offline reversal (e.g. e-transfer confirmation code). Stored in `notes`. |

**Order status gate** — refund is rejected unless the linked order is in one of:
- `Payment Received`
- `Delivered`
- `Completed`

**Payment status gate** — only payments with status `Completed` can be refunded.

**Refund amount** — same logic as the gateway refund: `total_before_charge` from the invoice when available; falls back to `payment.total − charge_amount`. The charge fee is always non-refundable.

**Automatic cascades on success:**

| Record | Before | After |
|---|---|---|
| Original payment | `Completed` | `Refunded` (notes appended with reason + manual_ref) |
| Invoice | `Paid` | `Refunded` |
| Order | `Payment Received`, `Delivered`, or `Completed` | `Canceled` |

A new refund `Payment` record is also created with negative `total`, `payment_stage = "Refund"`, `transaction_number = "MANUAL-REFUND-<original_txn>"`, and `parent_payment_id` set to the original payment's ID.

**Error cases:**
- `400` — `payment_source` missing or not an allowed manual source
- `400` — payment not in `Completed` status (already refunded, pending, failed, etc.)
- `400` — order status not in `Payment Received`, `Delivered`, or `Completed`
- `404` — payment not found
- `404` — linked order not found
- `409` — invoice already in a terminal state (`Refunded` or `Cancelled`)
- `409` — order already `Canceled`

**Response `200`**
```json
{
  "message": "Manual refund recorded successfully",
  "data": {
    "refund_amount":  45.00,
    "payment_source": "Cash",
    "order_status":   "Canceled",
    "invoice_status": "Refunded",
    "manual_ref":     "cash-12345"
  }
}
```

`manual_ref` is `null` when not provided in the request.

---

### PUT `/cancel/<payment_id>`
Cancel a pending payment.

---

### PUT `/failed/<payment_id>`
Mark a payment as failed.

---

### POST `/redeem-credit`
Redeem store credit toward an invoice. **Atomic:** creates both a Payment record and a credit ledger debit in a single request — both succeed or neither does.

**Request**
```json
{
  "invoice_id": "inv_abc123",
  "order_id": "order_def456",
  "client_id": "client_ghi789",
  "amount": "25.00",
  "payment_source": "Store Credit"
}
```

**Fields:**
- `invoice_id` (required): Invoice being paid
- `order_id` (required): Linked order
- `client_id` (required): Client redeeming credit
- `amount` (required): Decimal string, must be `> 0`, `<= credit_balance`, and `<= invoice.balance_due`
- `payment_source` (required): Always `"Store Credit"` for this endpoint

**Validation:**
- Returns `400` if `amount > credit_balance` (insufficient credit)
- Returns `400` if `amount > invoice.balance_due` (would overpay invoice)
- Returns `404` if invoice or order not found

**Response `201`**
```json
{
  "message": "Credit redeemed successfully",
  "data": {
    "payment_id": "pmt_xyz789",
    "credit_entry_id": "credit_xyz789",
    "amount": "25.00",
    "order_status": "Payment Received",
    "invoice_status": "Paid"
  }
}
```

**Side effects:**
- Creates a `Payment` record with `payment_type: "Internal"`, `payment_source: "Store Credit"`, `status: "Completed"`
- Creates a `ClientCreditEntry` ledger row with `amount: -25.00` (debit), `redeemed_via_payment_id` set to the new Payment's ID, `redeemed_at` set to now
- Cascades: computes new order/invoice status via payment outcome logic (same as any other payment)

---

## 8. Invoices

**Prefix:** `/api/invoices`

---

### POST `/create`
Generate an invoice for an order.

**Requires `X-Order-Token` when called with the ecom key** (admin key exempt) — `403` if
missing/mismatched. Token is checked against `order_id`.

**Request**
```json
{
  "order_id": "orders_abc",
  "charge_type": "CREDIT_CARD",
  "charge_amount": 12.66
}
```

---

### GET `/generate/<order_id>`
Preview invoice data without persisting. `invoice_number` is `null`: the
number is assigned when the invoice is created (`POST /create`), in the
tenant's `<PREFIX>-<YYMMDD>-<5 digits>` format.

---

### GET `/id/<invoice_id>`
Get invoice by ID.

**Requires `X-Order-Token` when called with the ecom key** (admin key exempt) — `403` if
missing/mismatched. Token is checked against the invoice's linked `order_id`. Also accepts
the derived order-view link token (see `GET /api/orders/<order_id>/link-token`).

---

### GET `/order/<order_id>`
Get all invoices for an order.

---

### GET `/list`
List all invoices. Supports pagination and optional server-side filters.

**Query params:**

| Param | Description |
|---|---|
| `limit` | Items per page (default `20`, max `100`) |
| `cursor` | Pagination cursor from previous response |
| `q` | Case-insensitive contains match on `invoice_number` or client full name (first + last) |
| `client_id` | Exact match on `client_id` |
| `order_id` | Exact match on `order_id` |
| `status` | Exact match on invoice status |
| `from` | `YYYY-MM-DD` — include invoices with `created_at ≥` this date (inclusive) |
| `to` | `YYYY-MM-DD` — include invoices with `created_at ≤` this date (inclusive) |

All params are optional and combinable. When any filter param is present, filtering happens server-side before pagination is applied.

> **Note:** When filters are active the pagination cursor is an integer-offset cursor (not a DynamoDB `LastEvaluatedKey`). Pass it back verbatim as with any other cursor.

**Response `200`**
```json
{
  "message": "Invoices retrieved successfully",
  "data": [ /* Invoice objects — each enriched with client_name */ ],
  "pagination": { /* see Pagination section */ }
}
```

Each invoice in the response includes an additional `client_name` field (resolved from the linked client record):
```json
{ "client_name": "Yassir Abdullah" }
```
`client_name` is an empty string `""` when no matching client is found.

---

### PUT `/update/<invoice_id>`
Update invoice fields.

---

### PUT `/update/status/<invoice_id>`
Update invoice status.

**Request**
```json
{ "status": "Paid" }
```

**Valid statuses:** `Draft` · `Pending` · `Sent` · `Paid` · `Overdue` · `Cancelled` · `Refunded` · `Credited`

All values are **Title case**. Requests with an unrecognized status string return `400`.

**Side effects:**
- When status is set to `Paid` and the invoice has an `order_id`, the order status is updated to `Payment Received`.
- When status is set to `Credited`, no automatic order update occurs (staff has already used the `POST /api/payments/redeem-credit` endpoint, which handles the cascade atomically).

---

### DELETE `/delete/<invoice_id>`
Delete an invoice.

---

### POST `/<invoice_id>/resync`
Re-derives the invoice's `items[]` and all computed money fields
(`sub_total`, `tax`, `pre_discount_total`, `discounted_subtotal`,
`discount_total`, `total_before_charge`, `total`, `balance_due`, etc.) from
the linked order's **current** state, in place. Reuses the same
normalization path as `POST /create`/`GET /generate/<order_id>` — this is a
re-run of invoice generation written over the existing record, not new math.

`invoice_id`, `invoice_number`, `client_id`, `created_at`, and `status` are
never changed by this endpoint.

**Request**
```json
POST /api/invoices/invoices_abc/resync
{}
```
No body required — the order is looked up via the invoice's own `order_id`.

**Response `200`**
```json
{
  "message": "Invoice resynced successfully",
  "data": { /* Invoice object, current shape */ }
}
```

**Response `400`** — linked order is not in `Draft` status:
```json
{ "message": "Order must be in Draft status to resync invoice" }
```

**Response `409`** — invoice already has one or more payments recorded (checked live against `PaymentDAO` via `InvoiceIdIndex`, not a stored field):
```json
{ "message": "Invoice has payments recorded and cannot be resynced" }
```

**Response `404`** — invoice not found, or its linked order no longer exists.

---

### POST `/<invoice_id>/reconcile-status`
Idempotent status-repair tool for invoices whose `status`/`payment_stage`
fields have drifted out of sync with their own payment records (e.g. after a
partial cascade failure, a race, or a retried request). Unlike `/resync`
(above), this **never** touches `items[]` or any money field
(`sub_total`, `tax`, `total`, `charge_amount`, etc.) — it only recomputes
derived status fields from the invoice's existing, persisted, non-refunded,
`Completed` payment records. Safe to call speculatively on any invoice,
including already-correct ones (health-check / periodic-sweep safe).

Recomputes, in order:
1. **`payment_stage`** on each linked payment — same rule as `POST
   /api/payments/create`: payments are walked oldest → newest by
   `payment_datetime`; the payment whose cumulative total first reaches
   `invoice.total` is corrected to `"Full"`, every other `Completed`
   payment is corrected to `"Partial"`. Only payments whose stored value
   disagrees are written; no other payment field is touched.
2. **`invoice.status`** — set to `"Paid"` only if the recomputed balance is
   `<= 0` **and** the current status isn't already terminal (`Paid`,
   `Refunded`, `Credited`, `Cancelled` are never overwritten).
3. **`order.status`** — forward-only, and only when step 2 just flipped the
   invoice to `Paid` in this call. If the order is at `Deposit Received` or
   `Payment Received`, it's advanced to `Payment Received`. If the order has
   already progressed further (`In Preparation` through `Delivered`) or is
   `Canceled`, it is left untouched and a `skipped_reason` is returned
   explaining why.

**Request**
```json
POST /api/invoices/invoices_b11852/reconcile-status
{}
```
No body required — everything is derived from the invoice's own existing
payment records.

**Response `200`**
```json
{
  "message": "Invoice reconciled",
  "data": {
    "invoice_id": "invoices_b11852",
    "changed": true,
    "invoice_status": { "before": "Pending", "after": "Paid" },
    "order_status": {
      "before": "Ready for pick-up",
      "after": "Ready for pick-up",
      "skipped_reason": "order already advanced past Payment Received"
    },
    "payments_corrected": [
      { "payment_id": "payments_a3de8f", "payment_stage": { "before": "Partial", "after": "Full" } }
    ]
  }
}
```
When nothing was out of sync, `"changed": false` is returned with
unchanged before/after pairs and an empty `payments_corrected[]` — this is
the expected (and safe) response when calling it a second time, or on a
healthy invoice.

`order_status.skipped_reason` is present only when an advance was
considered but not applied (`"order already advanced past Payment
Received"`, `"order is canceled"`, or `"no linked order found"`). It is
omitted when the order was actually advanced, or when step 2 didn't just
set the invoice to `Paid` (nothing to consider).

**Response `404`** — invoice not found.

**Auth note:** gated the same as every other endpoint — the global
`X-API-KEY` middleware. This backend has no per-route role enforcement
wired up (`require_auth`/`role_required` exist in `auth_service.py` but are
intentionally unused everywhere — see root `CLAUDE.md`), and no audit-log
table exists yet to append a record to. If role-gating or an audit trail is
needed for this operational tool, that's new infrastructure and should be
scoped as its own follow-up.

---

## 9. Markets

**Prefix:** `/api/markets`

Markets represent pickup locations (farmers markets, pop-ups, etc.) with scheduled operating dates.

---

### POST `/create`
Accepts a single object or array.

**Request**
```json
{
  "name": "Boyce Farmers Market — Fredericton",
  "status": "active",
  "market_type": "seasonal",
  "start_date": "2026-05-01",
  "end_date": "2026-10-31",
  "operation_days": [6],
  "hours": "7:30am – 1:00pm",
  "cutoff_day": 4,
  "cutoff_hour": 18,
  "location": {
    "civic_number": "665",
    "street_name": "George St",
    "town": "Fredericton",
    "province": "NB",
    "postal_code": "E3B 1K4",
    "country": "Canada",
    "latitude": null,
    "longitude": null
  },
  "extra_dates": [],
  "excluded_dates": [],
  "notes": [],
  "messages": []
}
```

**Notes:**
- `operation_days`: Python weekday integers — Mon=0, Tue=1, Wed=2, Thu=3, Fri=4, Sat=5, Sun=6.
- `cutoff_day`: weekday integer of the order cutoff day (e.g. `4` = Friday cutoff for a Saturday market).
- `cutoff_hour`: 24h integer (e.g. `18` = 6pm).
- `location.latitude`/`longitude`: if provided they are used as-is; otherwise geocoded automatically on save.

**Response `201`**
```json
{ "message": "Market record(s) created successfully", "data": { /* Market object or [markets] */ } }
```

---

### GET `/list`
List all markets. Supports pagination, search, and status filter.

**Query params:**

| Param | Description |
|---|---|
| `limit` | Items per page (default `20`, max `100`) |
| `cursor` | Pagination cursor from previous response |
| `q` | Case-insensitive substring search across `name` |
| `status` | Exact match on status (e.g. `active`, `inactive`) |

**Response `200`**
```json
{
  "message": "Markets retrieved successfully",
  "data": [ /* Market objects */ ],
  "pagination": { /* see Pagination section */ }
}
```

---

### GET `/active`
List active markets with pre-computed `available_dates` and active `messages`. Not paginated (active markets are typically few).

**Response `200`**
```json
{
  "message": "Active markets retrieved successfully",
  "data": [
    {
      "available_dates": [
        { "date": "2026-05-30", "label": "Boyce Farmers Market", "hours": "7:30am – 1:00pm", "type": "regular" }
      ],
      "messages": []
    }
  ]
}
```

---

### GET `/id/<market_id>`
Get market by ID.

---

### GET `/available-dates/<market_id>`
Get the computed list of available pickup dates for a market.

**Response `200`**
```json
{
  "message": "Available market dates retrieved successfully",
  "data": {
    "market_id": "markets_abc",
    "name": "Boyce Farmers Market",
    "location": { /* Address object */ },
    "dates": [
      { "date": "2026-05-30", "label": "...", "hours": "...", "type": "regular" }
    ]
  }
}
```

---

### PUT `/update/<market_id>`
Update market fields. If `location` is updated, geocoding runs only when address fields changed.

**Request** — send only fields to change:
```json
{
  "end_date": "2026-11-30",
  "location": {
    "civic_number": "665",
    "street_name": "George St",
    "town": "Fredericton",
    "province": "NB",
    "postal_code": "E3B 1K4",
    "country": "Canada"
  }
}
```

---

## 10. Users

**Prefix:** `/api/users`

---

### POST `/login`
**Request**
```json
{ "username": "admin", "password": "secret" }
```

**Response `200` — no MFA**
```json
{ "message": "Login successful", "data": { /* User object */ } }
```

**Response `200` — MFA required**
```json
{
  "message": null,
  "data": {
    "mfa_required": true,
    "mfa_type": "email",
    "user_id": "users_abc",
    "role": "ADMIN"
  }
}
```
An OTP is sent to the user's email. Call `/verify-otp` to complete login.

---

### POST `/verify-otp`
**Request**
```json
{ "user_id": "users_abc", "otp": "847291" }
```

**Response `200`**
```json
{ "message": "OTP challenge passed", "data": { "redirect": "/dashboard", "user": { /* User object */ } } }
```

---

### GET `/resend-otp/<user_id>`
Resend a new OTP to the user's email.

**Response `200`**
```json
{ "message": "New OTP sent as been sent to email on file", "data": { "user_id": "users_abc" } }
```

---

### POST `/forgot-password`
**Request**
```json
{ "email": "user@example.com" }
```

**Response `200`** (identical whether or not the email is registered; no `user_id`)
```json
{ "message": "If that email is registered, a reset code has been sent", "data": null }
```

---

### POST `/reset-password`
**Request**
```json
{
  "email": "user@example.com",
  "reset_code": "abc123",
  "new_password": "newSecret!"
}
```
`confirm_password` (or `confirmPassword`) is optional — when present it must match `new_password`. `password` is accepted as an alias for `new_password`.

**Response `200`**
```json
{ "message": "Password reset successful, please log in again with new password", "data": { "redirect": "/login" } }
```
A wrong code, an unknown email or an expired code all return the same `400` (`"Invalid or expired reset code"`). A reset code works once.

---

### POST `/update-password`
**Request**
```json
{ "user_id": "users_abc", "current_password": "old", "new_password": "new" }
```

---

### GET `/logout`
Clears session.

---

### POST `/create`
Create a new user account. No password in the payload: a random temporary hash is generated and a "Set your password" email is sent with a link to `ADMIN_URL?email=...&reset_code=...`.

Only these fields are read; anything else is ignored: `username`, `email` (both required), `first_name`/`firstname`, `last_name`/`lastname`, `phone`, `role`, `status`, `mfa`, `client_id`. The user ID is always generated (a `user_id` in the payload is ignored, so a request can never replace an existing user), and a password, password hash, one-time code, reset code or `tenant_id` is ignored.

**Request**
```json
{
  "username": "jdoe",
  "email": "jdoe@example.com",
  "role": "MANAGER",
  "mfa": "email",
  "first_name": "Jane",
  "last_name": "Doe"
}
```
`role` defaults to `VIEWER`, `status` to `active`, `mfa` to `email`. A `role`, `status` or `mfa` outside the allowed values returns `400`. Username and email must be unused in the tenant (`400`).

If the email belongs to a previously deleted account, that record is reactivated (same `user_id`, old password discarded) instead of a new one being created; a set-password link is sent in both cases.

**Response `201`** (new user) / **`200`** (deleted account reactivated)
```json
{ "message": "User created", "data": { /* User object */ } }
```

---

### GET `/list`
List all users. Supports pagination, search, status, and role filters.

**Query params:**

| Param | Description |
|---|---|
| `limit` | Items per page (default `20`, max `100`) |
| `cursor` | Pagination cursor from previous response |
| `q` | Case-insensitive substring search across `username`, `email`, `firstname`, `lastname` |
| `status` | Exact match on status (e.g. `active`, `inactive`, `suspended`) |
| `role` | Exact match on role (e.g. `VIEWER`, `MANAGER`, `ADMIN`, `SUPER_ADMIN`) |

**Response `200`**
```json
{
  "message": "Users retrieved successfully",
  "data": [ /* User objects */ ],
  "pagination": { /* see Pagination section */ }
}
```

---

### GET `/id/<user_id>`
Get user by ID.

---

### PUT `/update/<user_id>`
Update user profile fields: `first_name`/`firstname`, `last_name`/`lastname`, `email`, `phone`. Any other field (role, status, mfa, password hash, ...) returns `400` naming it: those have their own routes. An email already used by another active user returns `400`.

**Request**
```json
{ "first_name": "Romy", "email": "romy@sweetvanilla.ca" }
```

---

### PUT `/<user_id>/role`
**Request**
```json
{ "role": "ADMIN" }
```
**Valid roles:** `SUPER_ADMIN` · `ADMIN` · `MANAGER` · `VIEWER`. Only `role` is accepted; any other field returns `400`.

---

### PUT `/<user_id>/mfa`
**Request**
```json
{ "mfa": "email" }
```
**Valid values:** `none` · `email` · `sms` · `push` · `otp`. Only `mfa` is accepted.

---

### PUT `/<user_id>/status`
**Request**
```json
{ "status": "active" }
```
**Valid values:** `active` · `inactive` · `suspended` · `deleted`. Only `status` is accepted.

---

### PUT `/<user_id>/grant-admin`
Grant the `ADMIN` role to a user.

**Response `200`**
```json
{ "message": "User granted admin role", "data": { /* User object */ } }
```

---

### PUT `/<user_id>/revoke-admin`
Revoke the `ADMIN` role from a user (demotes to `VIEWER`). Returns `400` if the user is not currently an admin.

**Response `200`**
```json
{ "message": "User admin role revoked", "data": { /* User object */ } }
```

---

### DELETE `/<user_id>`
Soft-delete a user account (sets `status = deleted`).

**Response `200`**
```json
{ "message": "User deleted successfully", "data": { "user_id": "users_abc" } }
```

---

### POST `/bulk-create`
Create multiple user accounts in one request. Accepts a single object `{}` or an array `[{}, {}]`. Each entry follows the same rules as `POST /create` (same readable fields, generated user IDs): `email` and `username` are required, uniqueness is enforced per entry (including between entries of the same request), and a password-reset link email is sent to each successfully created user. Failed entries are collected in `errors[]`.

**Request**
```json
[
  { "email": "alice@example.com", "username": "alice", "first_name": "Alice", "last_name": "Smith" },
  { "email": "bob@example.com", "username": "bob", "first_name": "Bob", "last_name": "Jones", "role": "MANAGER" }
]
```

**Response `201`**
```json
{
  "message": "2 user(s) created successfully",
  "data": {
    "created": [ /* User objects */ ],
    "errors": []
  }
}
```

---

### PUT `/bulk-update`
Update multiple user accounts. Each entry must include `user_id`. Only provided fields are applied, and only these: `first_name`/`firstname`, `last_name`/`lastname`, `email`, `phone`, `role`, `status`, `mfa` (values validated). An entry with any other field fails with that field named in `errors[]`.

**Request**
```json
[
  { "user_id": "users_abc", "first_name": "Alicia" },
  { "user_id": "users_def", "status": "inactive" }
]
```

**Response `200`**
```json
{
  "message": "2 user(s) updated successfully",
  "data": {
    "updated": [ /* User objects */ ],
    "errors": []
  }
}
```

---

## 11. Admin *(deprecated)*

**Prefix:** `/api/admin`

> All endpoints in this section return `410 Gone`. Use the canonical replacements listed below.

| Deprecated endpoint | Canonical replacement |
|---|---|
| `GET /users/list` | `GET /api/users/list` |
| `GET /users/get/<user_id>` | `GET /api/users/id/<user_id>` |
| `POST /users/create` | `POST /api/users/create` |
| `PUT /users/<user_id>/update` | `PUT /api/users/update/<user_id>` |
| `PUT /users/grant/<user_id>/admin` | `PUT /api/users/<user_id>/grant-admin` |
| `PUT /users/revoke/<user_id>/admin` | `PUT /api/users/<user_id>/revoke-admin` |
| `DELETE /users/<user_id>/delete` | `DELETE /api/users/<user_id>` |
| `PATCH /override/<order_id>` | `PATCH /api/orders/<order_id>/override-status` |
| `PUT /override/<order_id>/items` | `PUT /api/orders/<order_id>/override-items` |
| `PUT /override/<order_id>/delivery/address` | `PUT /api/orders/<order_id>/override-address` |

---

## 12. Analytics

**Prefix:** `/api/stats`

All analytics endpoints are `GET`, return aggregated data, and take no request body unless specified.

---

### GET `/dashboard`
Returns aggregated key metrics. Optionally breaks down revenue by time period.

**Query params:**

| Param | Description |
|---|---|
| `period` | `hourly` · `daily` · `weekly` · `monthly` — when provided, adds `revenue_by_period` to the response |

**Response `200`**
```json
{
  "message": "Dashboard stats",
  "data": {
    "total_orders": 142,
    "total_revenue": 18000.00,
    "total_clients": 87,
    "total_items": 34,
    "order_status_counts": {
      "Draft": 5,
      "Placed": 12,
      "Confirmed": 8,
      "Deposit Received": 4,
      "Payment Received": 3,
      "In Preparation": 7,
      "Ready for pick-up": 2,
      "Ready for delivery": 1,
      "In Transit": 1,
      "Delivered": 60,
      "Completed": 38,
      "Canceled": 4
    },
    "revenue_recognition": {
      "Draft":     1200.00,
      "Pending":   3400.00,
      "Sent":      2100.00,
      "Paid":      11200.00,
      "Overdue":   800.00,
      "Cancelled": 300.00,
      "Refunded":  1000.00
    },
    "top_items": [
      { "name": "Vanilla Cake 6\"", "sold": 42 },
      { "name": "Macaron Box (12)", "sold": 31 }
    ],
    "recent_orders": [
      {
        "order_id": "orders_abc",
        "client_name": "Jane O'Brien",
        "status": "In Preparation",
        "total": 145.00,
        "created_at": "2026-05-27"
      }
    ]
  }
}
```

**Field notes:**

| Field | Description |
|---|---|
| `total_revenue` | Sum of `total_before_charge` from **Paid** invoices only |
| `order_status_counts` | Pre-seeded with every `OrderStatus` value — count is `0` when no orders exist in that state |
| `revenue_recognition` | Sum of `total_before_charge` grouped by invoice status — all statuses always present, `0.00` when none |
| `top_items` | Top 5 items by quantity sold, excluding Canceled orders |
| `recent_orders.client_name` | Resolved to `first_name last_name` from the client record; falls back to `client_id` if client not found |
| `recent_orders.total` | Invoice `total_before_charge` when an invoice exists; otherwise sum of `price × quantity` from order items |

**Additional fields when `?period` is provided:**
```json
{
  "data": {
    "period": "daily",
    "revenue_by_period": [
      { "label": "2026-05-26", "revenue": "1240.50", "order_count": 8 }
    ]
  }
}
```

`revenue_by_period` is sourced from **Paid invoices** (`total_before_charge`), not raw order item totals.

**`revenue_by_period` label format by period:**

| Period | Format | Example |
|---|---|---|
| `hourly` | `YYYY-MM-DDTHH` | `"2026-05-26T14"` |
| `daily` | `YYYY-MM-DD` | `"2026-05-26"` |
| `weekly` | `YYYY-Www` | `"2026-W22"` |
| `monthly` | `YYYY-MM` | `"2026-05"` |

---

### GET `/revenue`
Revenue trend over time, sourced from **Paid invoices** (`total_before_charge`).

**Query params:**

| Param | Required | Description |
|---|---|---|
| `period` | ✅ | `daily` · `weekly` · `monthly` · `yearly` |

**Period behaviour:**

| Period | Coverage | Label format | Example |
|---|---|---|---|
| `daily` | Last 24 hours, by hour | `"HH:00"` | `"09:00"` |
| `weekly` | Last 7 days, by weekday | `"ddd"` | `"Mon"`, `"Tue"` |
| `monthly` | Last 12 months, by month | `"Mon YYYY"` | `"Jan 2026"` |
| `yearly` | Last 5 calendar years, by year | `"YYYY"` | `"2022"` |

All buckets are always present in the response — `amount` is `0.00` for periods with no paid invoices.

**Response `200`**
```json
{
  "message": "Revenue trend",
  "data": [
    { "label": "Jan 2026", "amount": 4200.00 },
    { "label": "Feb 2026", "amount": 5810.50 }
  ]
}
```

**Error `400`** — invalid `period` value.

---

### GET `/revenue-by-source`
All-time revenue breakdown by payment gateway/channel. Only `Completed` payments with `payment_stage ≠ "Refund"` are counted.

**No query params.**

**Response `200`**
```json
{
  "message": "Revenue by source",
  "data": [
    { "source": "Helcim",     "amount": 12400.00 },
    { "source": "Square",     "amount": 3200.00 },
    { "source": "Cash",       "amount": 800.00 },
    { "source": "E-Transfer", "amount": 1400.00 },
    { "source": "Internal",   "amount": 200.00 }
  ]
}
```

`source` values match `PaymentSource` enum exactly. All five sources are always present — `amount` is `0.00` when no payments exist for that source.

---

### GET `/by-market`
Revenue breakdown grouped by market (delivery method) for the requested time window. Revenue is sourced from Paid invoices only (`total_before_charge`), consistent with all other revenue figures.

**Query params:**

| Param | Required | Values |
|---|---|---|
| `period` | Yes | `daily` · `weekly` · `monthly` · `yearly` |

Period windows mirror `/revenue`:
- `daily` — last 24 hours
- `weekly` — last 7 days
- `monthly` — last 12 months
- `yearly` — last 5 calendar years

**Response `200`** — array sorted by `revenue` descending:
```json
{
  "message": "Revenue by market",
  "data": [
    {
      "market_name": "Pickup - Boyce Farmers Market — Fredericton",
      "order_count": 12,
      "revenue": 487.50,
      "avg_order_value": 40.63,
      "top_item": "Vanilla Cake"
    },
    {
      "market_name": "Delivery",
      "order_count": 5,
      "revenue": 210.00,
      "avg_order_value": 42.00,
      "top_item": "Macaron Box (12)"
    }
  ]
}
```

`top_item` is the item name with the highest total quantity sold across orders in the period for that market. `top_item` is `null` when no order items exist. Only orders linked to a Paid invoice are included.

**Response `400`** — invalid `period` value.

---

### Other analytics endpoints

| Route | Description |
|---|---|
| `/stats/orders/advanced` | Orders grouped by filter |
| `/stats/revenue/by/<period>` | Revenue grouped by `day` / `week` / `month` |
| `/stats/top-items/by/<period>` | Top selling items by period |
| `/stats/status-distribution` | Count per order status |
| `/stats/average-order-value` | `{ "average_order_value": 87.50 }` |
| `/stats/orders-per-client` | `{ "clients_abc": 4 }` |
| `/stats/revenue-per-client` | `{ "clients_abc": 350.00 }` |
| `/stats/orders-per-item` | `{ "items_abc": 12 }` |
| `/stats/order-value-distribution` | `{ "0-50": 5, "51-100": 12, ... }` |
| `/stats/repeat-customers` | `["clients_abc", "clients_def"]` |

---

## 13. Shared Schemas

> **Status string canon** — two domain objects intentionally use different spellings:
> - **Orders:** `Canceled` (one `l`) — e.g. `DELETE /cancel/<order_id>`, refund cascades, `PATCH /status/<order_id>`
> - **Invoices:** `Cancelled` (two `l`s) — e.g. valid invoice statuses list, `PUT /update/status/<invoice_id>`
>
> This is not a typo. Callers must use the correct spelling per domain or the backend will return `400`.

### Address object
```json
{
  "address_id": "address_abc",
  "civic_number": "152",
  "street_name": "Arlington Cres",
  "town": "Saint John",
  "province": "NB",
  "postal_code": "E2K 0G2",
  "country": "Canada",
  "latitude": "45.2697",
  "longitude": "-66.0623",
  "geocode_source": "nominatim"
}
```
`geocode_source`: `"nominatim"` (auto-geocoded) · `"payload"` (provided by caller) · `""` (not geocoded)

---

### Client object
```json
{
  "client_id": "clients_abc",
  "first_name": "Yassir",
  "last_name": "Abdullah",
  "email": "y@example.com",
  "phone_number": "5068983012",
  "client_type": "individual",
  "status": "active",
  "billing_address": { /* Address object */ },
  "notes": [],
  "credit_balance": "75.00",
  "created_at": "2026-05-21T10:00:00",
  "updated_at": "2026-05-21T10:00:00"
}
```

**`status` values:** `active` · `inactive` · `deleted` · `merged`

**`credit_balance`:** Computed field (string, monetary format). Sum of all `ClientCreditEntry` amounts for this client. Always `>= 0`. Never stored — derived from the ledger at response time.

When `status = "merged"`, the record also includes:
```json
{ "merged_into": "clients_abc" }
```

---

### Order object
```json
{
  "order_id": "orders_abc",
  "client_id": "clients_abc",
  "status": "Draft",
  "source": "in-store",
  "delivery_method": "Pickup - Area 506 — Saint John",
  "delivery_date": "2026-05-30",
  "delivery_note": "Leave at door",
  "delivery_address": { /* Address object */ },
  "orderItems": [ /* OrderItem objects */ ],
  "discount_ids": [],
  "allow_partial_payment": false,
  "created_at": "2026-05-21T10:00:00",
  "updated_at": "2026-05-21T10:00:00"
}
```

**`source` values:** `"ecommerce"` · `"in-store"` (default). Set on order create; used to distinguish web storefront orders from admin-entered orders.

**`allow_partial_payment`:** Boolean flag (default `false`). When `true`, the order accepts partial payments and can transition to `Deposit Received` status. Settable via `PATCH /api/orders/<order_id>/partial-payment` while order is in `Draft` or `Payment Received` status.

---

### OrderItem object
```json
{
  "item_id": "items_abc",
  "option_id": "itemoptions_xyz",
  "quantity": 2,
  "price": "150.00",
  "is_taxable": true
}
```

> `is_taxable` is resolved from the item master on order/preorder create — do not send it in create payloads.

---

### Order summary line (items array in `/full`)
```json
{
  "item_id": "items_abc",
  "category_id": "categories_abc",
  "name": "Vanilla Cake",
  "quantity": 2,
  "option_id": "itemoptions_xyz",
  "option_name": "6 inch",
  "unit_price": "150.00",
  "subtotal": "300.00",
  "discounts": [
    { "discount_id": "...", "name": "Summer Sale", "scope": "order", "type": "percent", "amount": "45.00" }
  ],
  "discounted_subtotal": "255.00",
  "is_taxable": true,
  "tax": "40.50"
}
```
A delivery line item appears in this array when `delivery_method == "Delivery"`:
```json
{
  "item_id": "delivery",
  "name": "Delivery Charge",
  "category_id": "delivery",
  "quantity": 1,
  "unit_price": "15.00",
  "subtotal": "15.00",
  "discounts": [],
  "discounted_subtotal": "15.00",
  "is_taxable": false,
  "tax": "0.00"
}
```

A tip line item appears in this array when a tip sentinel was included in `orderItems`:
```json
{
  "item_id": "tip",
  "name": "Tip",
  "category_id": "tip",
  "quantity": 1,
  "option_id": "10%",
  "option_name": "10%",
  "unit_price": "27.25",
  "subtotal": "27.25",
  "discounts": [],
  "discounted_subtotal": "27.25",
  "is_taxable": false,
  "tax": "0.00"
}
```
Tip lines are never discounted. `is_taxable` reflects the tenant's `tax.tip_taxable` setting (default `false`). `option_id` and `option_name` both carry whatever string was stored on the `OrderItem` (e.g. `"10%"` for a percentage-based tip label). Pass `option_id` in the request to store a display label.

---

### Item object
```json
{
  "item_id": "items_abc",
  "name": "Vanilla Cake",
  "description": "Classic vanilla",
  "price": 45.00,
  "category_id": "categories_abc",
  "is_taxable": true,
  "is_front_visible": true,
  "status": "active",
  "sku": "VC-001",
  "options": [
    { "option_id": "itemoptions_xyz", "name": "6 inch", "price": 45.00, "price_range": "45-65", "status": "active", "sort_order": 0 }
  ],
  "sizes": [],
  "images": [],
  "associated_item_ids": [],
  "sort_order": 0,
  "created_at": "2026-05-01T00:00:00",
  "updated_at": "2026-05-01T00:00:00"
}
```

| Field | Default | Description |
|---|---|---|
| `is_front_visible` | `true` | Whether the item should appear in front-end listing endpoints. Use `?front_visible=false` on list endpoints to retrieve hidden items. |
| `sort_order` | append-to-end (see `POST /create`) | Nullable integer controlling display order within `category_id`. Drives the sort on `GET /list`, `GET /list/category/<category_id>`. Reorder via `PUT /bulk-update` with `{item_id, sort_order}` pairs. |
| `options[]` | — | Always returned sorted ascending by each option's own `sort_order`, with name-alpha as the tiebreak when `sort_order` is `null`/equal — on every endpoint that returns an Item, not just `GET /id/<item_id>`. |

**Option object fields:**

| Field | Default | Description |
|---|---|---|
| `option_id` | auto-generated | Unique option identifier |
| `name` | — | Display name (e.g. `"6 inch"`) |
| `price` | `"0.00"` | Base price for this option |
| `price_range` | `"0"` | Display price range string shown to customers when choices are available (e.g. `"45-65"`). Set to the lowest–highest price across related choices; `"0"` means no range to display. |
| `status` | `"inactive"` | `"active"` or `"inactive"` |
| `bundle_available` | `true` | Whether this option can be part of a bundle |
| `bundle_price` | `"0.00"` | Bundle-specific price override |
| `capacity` | `null` | Optional capacity limit |
| `sort_order` | append-to-end | Nullable integer controlling display order among this item's own other options (no cross-item meaning). If omitted on a new option, defaults to `max(sort_order among this item's options) + 1` (`0` if none set yet) — never `0` outright. Settable via `POST /create` (inline), `POST /create-item-option`, `PUT /update-item-option/<item_id>`, and `PUT /update/<item_id>` (full `options[]` resubmission). |

---

### Market object
```json
{
  "market_id": "markets_abc",
  "name": "Boyce Farmers Market — Fredericton",
  "status": "active",
  "market_type": "seasonal",
  "start_date": "2026-05-01",
  "end_date": "2026-10-31",
  "operation_days": [6],
  "hours": "7:30am – 1:00pm",
  "cutoff_day": 4,
  "cutoff_hour": 18,
  "location": { /* Address object */ },
  "extra_dates": [],
  "excluded_dates": [],
  "notes": [],
  "messages": [],
  "created_at": "2026-01-01T00:00:00",
  "updated_at": "2026-01-01T00:00:00"
}
```

---

### User object
```json
{
  "user_id": "users_abc",
  "username": "jdoe",
  "email": "jdoe@sweetvanilla.ca",
  "role": "ADMIN",
  "status": "active",
  "mfa": "none",
  "created_at": "2026-01-01T00:00:00",
  "updated_at": "2026-01-01T00:00:00"
}
```

---

### Payment object
```json
{
  "payment_id": "payments_abc",
  "order_id": "orders_abc",
  "invoice_id": "invoices_abc",
  "client_id": "clients_abc",
  "total": "389.26",
  "sub_total": "350.00",
  "tax": "22.50",
  "discount": "0.00",
  "payment_method": "Online",
  "payment_type": "Credit Card",
  "payment_source": "Helcim",
  "payment_stage": "Full",
  "status": "Completed",
  "charge_type": "CREDIT_CARD",
  "charge_amount": "16.76",
  "transaction_number": "txn_48945781",
  "notes": "Helcim txn 48945781",
  "parent_payment_id": null,
  "created_at": "2026-05-21T10:00:00",
  "updated_at": "2026-05-21T10:00:00"
}
```

| Field | Notes |
|---|---|
| `client_id` | Denormalized from the order's client. May be `null` on records created before v1.6. |
| `payment_source` | Gateway/channel that processed the payment. `null` on records created before v1.7. Used to route refunds. |
| `parent_payment_id` | Set on refund records — points back to the original payment that was reversed. |

> All monetary fields are returned as strings to avoid floating-point precision issues.

---

### Invoice object
```json
{
  "invoice_id": "invoices_abc",
  "invoice_number": "INV-1779720367",
  "order_id": "orders_abc",
  "client_id": "clients_abc",
  "status": "Paid",
  "items": [
    {
      "item_id": "items_abc",
      "name": "Vanilla Cake",
      "quantity": "1",
      "unit_price": "150.00",
      "subtotal": "150.00",
      "discounts": [],
      "discounted_subtotal": "150.00",
      "tax": "22.50"
    }
  ],
  "payments": [],
  "discounts": [],
  "pre_discount_total": "150.00",
  "discounted_subtotal": "150.00",
  "discount_total": "0.00",
  "taxable_subtotal": "150.00",
  "non_taxable_subtotal": "0.00",
  "tax": "22.50",
  "total_before_charge": "172.50",
  "charge_type": "CREDIT_CARD",
  "charge_amount": "7.76",
  "tip_amount": "10.00",
  "tip_tax": "0.00",
  "total_before_tip": "162.50",
  "total": "172.50",
  "balance_due": "0.00",
  "credit_entry_id": null,
  "payments": [
    {
      "payment_id": "pmt_abc123",
      "order_id": "orders_abc",
      "invoice_id": "invoices_abc",
      "payment_type": "Credit Card",
      "payment_source": "Helcim",
      "total": "180.26",
      "payment_stage": "Full",
      "status": "Completed",
      "payment_datetime": "2026-05-21T10:30:00",
      "created_at": "2026-05-21T10:30:00",
      "updated_at": "2026-05-21T10:30:00"
    }
  ],
  "created_at": "2026-05-21T10:00:00",
  "updated_at": "2026-05-21T10:00:00"
}
```

**`status` canonical values (all Title case):** `Draft` · `Pending` · `Sent` · `Paid` · `Overdue` · `Cancelled` · `Refunded` · `Credited`

- **`Credited`:** Invoice was settled via store credit redemption instead of a money refund. Distinct from `Refunded` for financial reporting (business retained the money as store credit, not a true refund).

**`balance_due`:** Read-only computed field. Amount still owed on the invoice. Calculated as `total - sum(completed non-refund payments)`. Clamped at `"0.00"` (never negative). Useful for partial payment workflows to display outstanding balance to staff. See `payments[]` array below for breakdown.

**`charge_amount`:** Read-only computed field (as of v4.5) — recomputed live on every read as `sum(payment.charge_amount for payment in payments if payment.payment_stage != "Refund" and payment.status in ("Completed", "Refunded"))`. Processing fees are never refunded (store policy applies to full and partial/installment refunds alike), so a payment's fee stays counted even after that payment's own `status` moves to `Refunded` — only the separate refund ledger record (`payment_stage == "Refund"`) is excluded, to avoid double-counting the reversal. This correctly aggregates fees across multi-installment invoices where each payment carries its own gateway fee, instead of freezing at the single-payment estimate supplied at invoice generation time (`POST /create`'s `charge_amount` request field still seeds the value used before any payments exist, but no longer determines the value once payments are recorded).

**`credit_entry_id`:** Optional reference to the `ClientCreditEntry` record when the invoice was settled via store credit. `null` if settled via real payment. Used for audit trail linking.

**`payments`:** Array of Payment objects linked to this invoice. Each includes `status` and `payment_stage` for installment tracking. Always sorted by `created_at` ascending (oldest first). Empty array if no payments yet.

> All monetary fields (including per-line `quantity`, `unit_price`, `subtotal`, `tax`) are returned as strings.

---

### Error response
```json
{ "message": "Descriptive error", "data": null }
```

| Status | Meaning |
|---|---|
| `400` | Validation error or bad payload |
| `401` | Invalid credentials |
| `404` | Resource not found |
| `500` | Unexpected server error |

---

## 14. Notifications / Inquiries

**Prefix:** `/api/notifications`

Handles custom-product / contact-us inquiries submitted via the shop front. Each inquiry is persisted to DynamoDB and triggers two fire-and-forget transactional emails.

---

### POST `/inquiry`

Submit a custom order inquiry. Saves the record first; emails are fire-and-forget and never block the response.

**Request body**

| Field | Type | Required | Constraints | Description |
|---|---|---|---|---|
| `first_name` | string | yes | max 100 chars | Customer first name |
| `last_name` | string | yes | max 100 chars | Customer last name |
| `email` | string | yes | valid email, max 254 chars | Customer email — confirmation sent here |
| `message` | string | yes | max 1000 chars | Custom order request |
| `subject` | string | no | max 200 chars | Subject line. Default: the tenant's `email.custom_product_subject` setting (`"Custom Order Inquiry"`) |
| `phone` | string | no | max 30 chars | Customer phone (E.164 or local) |
| `expected_date` | string | no | max 100 chars | Desired event/pickup date (free text) |
| `expected_location` | string | no | max 200 chars | Desired pickup market or event location |
| `client_id` | string | no | — | Optional link to an existing client record |

**Example request**
```json
{
  "first_name": "Marie",
  "last_name": "Dupont",
  "email": "marie@example.com",
  "message": "3 dozen macarons in lavender and pistachio for a wedding on June 20.",
  "subject": "Custom Order Inquiry",
  "phone": "506-555-1234",
  "expected_date": "June 20, 2026",
  "expected_location": "Uptown Saint John Market"
}
```

**201 Created**
```json
{
  "message": "Inquiry sent successfully",
  "data": {
    "inquiry_id": "inquiries_a1b2c3",
    "first_name": "Marie",
    "last_name": "Dupont",
    "email": "marie@example.com",
    "message": "3 dozen macarons...",
    "subject": "Custom Order Inquiry",
    "phone": "506-555-1234",
    "expected_date": "June 20, 2026",
    "expected_location": "Uptown Saint John Market",
    "client_id": null,
    "received_at": "2026-06-01T14:32:00",
    "internal_email_status": "sent",
    "internal_email_sent_at": "2026-06-01T14:32:01",
    "customer_email_status": "sent",
    "customer_email_sent_at": "2026-06-01T14:32:01",
    "status": "received",
    "status_updated_at": null,
    "created_at": "2026-06-01T14:32:00",
    "updated_at": "2026-06-01T14:32:01"
  }
}
```

Email statuses: `"pending"` → `"sent"` or `"failed"`. A `"failed"` status means the email send failed but the inquiry record was still saved.

**400 Bad Request** — validation failure
```json
{ "message": "Missing required field: email", "data": null }
```

Possible validation messages:
- `"Missing required field: first_name"`
- `"Missing required field: last_name"`
- `"Missing required field: email"`
- `"Missing required field: message"`
- `"Invalid email address"`
- `"Message must be 1000 characters or fewer"`

**500 Internal Server Error** — only if the DB write itself fails (not email)
```json
{ "message": "Failed to send inquiry", "data": null }
```

---

### GET `/inquiries` · GET `/inquiries/list`

Paginated list of all inquiries. Admin use only. Both URLs are equivalent.

**Query params:** `?limit=N&cursor=<str>` (standard pagination)

**200 OK**
```json
{
  "message": "Inquiries retrieved",
  "data": [ { "inquiry_id": "...", "first_name": "...", ... } ],
  "pagination": { "limit": 20, "cursor": null, "next_cursor": null, "has_more": false }
}
```

---

### GET `/inquiries/<inquiry_id>`

Retrieve a single inquiry by ID.

**200 OK** — returns full inquiry object (same shape as POST response `data`)

**404 Not Found**
```json
{ "message": "Inquiry not found", "data": null }
```

---

### PATCH `/inquiries/<inquiry_id>/status`

Advance an inquiry through the status workflow. Transitions are strictly linear and must follow the graph below — skipping steps or going backwards is rejected.

**Transition graph:** `received` → `read` → `actioned` → `complete`

**Request body**

| Field | Type | Required | Description |
|---|---|---|---|
| `status` | string | yes | Target status. One of: `received`, `read`, `actioned`, `complete` |

**Example request**
```json
{ "status": "read" }
```

**200 OK** — returns the updated inquiry object (same shape as POST response `data`, with `status` and `status_updated_at` reflecting the new values)

**400 Bad Request** — invalid status value or invalid transition
```json
{ "message": "Invalid status. Must be one of: actioned, complete, read, received", "data": null }
```
```json
{ "message": "Cannot transition from 'received' to 'actioned'", "data": null }
```
```json
{ "message": "Missing required field: status", "data": null }
```

**404 Not Found**
```json
{ "message": "Inquiry not found", "data": null }
```

---

### POST `/order-confirmation`

Explicitly (re)send the order-confirmation email for an existing order. This is the endpoint the shop front calls once, right after the customer confirms an order (e.g. a clone/reorder flow that pre-creates a scratch `Draft` order via `suppress_confirmation: true` on `POST /api/preorders/create`, then confirms here once the customer actually places it).

This is an **order-scoped endpoint** — reachable by both API keys, but the ecom key must present a valid `X-Order-Token` for the order (same rule as the other order-scoped endpoints in §2 Orders; see top-of-document Auth section). The admin key is exempt from the token check.

**Request body**

| Field | Type | Required | Description |
|---|---|---|---|
| `order_id` | string | yes | Order to send the confirmation for |

**Headers:** `X-API-KEY` (required), `X-Order-Token` (required for the ecom key; not needed for the admin key)

**Example request**
```json
{ "order_id": "orders_ab12cd" }
```

**200 OK**
```json
{ "message": "Confirmation email sent", "data": { "email": "y@example.com" } }
```

**400 Bad Request**
```json
{ "message": "order_id is required", "data": null }
```

**403 Forbidden** — ecom key with missing/mismatched `X-Order-Token`
```json
{ "message": "Forbidden", "data": null }
```

**404 Not Found**
```json
{ "message": "Order orders_ab12cd not found", "data": null }
```

**500 Internal Server Error** — e.g. the order's client has no email address, or the send itself failed
```json
{ "message": "Client has no email address", "data": null }
```

**Notes:**
- The recipient (`client_id`) is always derived from the order record itself — any `client_id` in the request body is ignored.
- The email's embedded order link is populated using the `X-Order-Token` header passed on this call; omit the header (admin key) and the link is left blank rather than emitting a broken one.

---

### Email behaviour

Two transactional emails are sent on every successful `POST /inquiry`. Both are **fire-and-forget** — failures are logged and reflected in `internal_email_status` / `customer_email_status` on the record, but never surface to the caller.

**Internal boutique notification**
- **To:** the tenant's internal orders address (`email.orders_group` setting, else `store.email`)
- **Subject:** `[Custom Inquiry] {subject} — {first_name} {last_name}`
- **Template:** `src/email_template/inquiry_internal.py`

**Customer confirmation**
- **To:** `{email}` (from payload)
- **Subject:** `We received your inquiry — {store name}`
- **Template:** `src/email_template/inquiry_confirmation.py`

### Settings

Per-tenant settings (not env vars): `store.email` (internal recipient and Reply-To), `store.name` (subject and display name), `email.custom_product_subject` (default subject, `Custom Order Inquiry`). Both emails are sent from the tenant's own verified sender, or the shared platform sender. A tenant with no usable sender gets `"failed"` statuses; the request still returns `201`.

---

## 15. DB Setup

**Endpoint:** `POST /api/platform/setup-db`
**Auth:** the **platform key** only (tenant admin and ecom keys → `403`)
**Payload:** none

Idempotent DynamoDB table bootstrap of **every table of the environment**: the platform tables and the shared tenant tables. All tenants' records live in the same tables, keyed by `tenant_id`, so this runs once per environment; adding a tenant creates no table. Safe to call on a fresh environment or after a partial setup: it only ever creates missing tables.

**Tables bootstrapped (in order):**
`Tenants`, `TenantApiKeys`, then `Categories`, `Items`, `Discounts`, `Clients`, `Orders`, `Payments`, `Invoices`, `Markets`, `Users`, `Inquiries`, `ClientCreditEntries`, `PayLinkConsumption`, `PaymentClaims` (table names in responses are the physical names, with the environment prefix, e.g. `nh_test_Orders`)

`POST /api/setup-db` (tenant admin key) was **removed in 7.5**: a tenant key never creates or alters tables.

**Per-table logic:**

| Condition | Result |
|---|---|
| Table does not exist | Created |
| Table exists, has ≥ 1 item | Skipped (`"table exists and has data"`) |
| Table exists, is empty | Skipped (`"table exists (empty)"`) |

Each table runs independently — a failure on one is collected in `errors[]` without aborting the rest.

---

### POST `/api/platform/setup-db`

**200 OK — all tables processed successfully**
```json
{
  "message": "Tables are ready",
  "data": {
    "tables": [
      { "table": "nh_test_Tenants", "status": "created" },
      { "table": "nh_test_Items", "status": "skipped", "reason": "table exists and has data" },
      { "table": "nh_test_Discounts", "status": "skipped", "reason": "table exists (empty)" }
    ],
    "errors": []
  }
}
```

**500 Internal Server Error — one or more tables failed**

HTTP status is `500` only when `data.errors[]` is non-empty. Successfully processed tables are still included in `data.tables[]`.

```json
{
  "message": "Some tables could not be created",
  "data": {
    "tables": [
      { "table": "nh_test_Categories", "status": "created" }
    ],
    "errors": [
      { "table": "nh_test_Orders", "error": "..." }
    ]
  }
}
```

---

## 16. Pay-Link Payments

**Prefix:** `/api/pay-link`

A separate, self-serve payment namespace for `sw-ecom-lambda`'s
customer-facing "pay balance" page. Deliberately isolated from the
`X-Order-Token` gate used everywhere else in this contract — this flow has
no checkout session and can never obtain one. See `sw-db-lambda`'s
`CLAUDE.md` → "Pay-Link Payment Flow" for the full design.

**Credential — `X-Pay-Link-Token` header:** a self-describing `<exp>.<hmac>`
token, minted by staff (admin key) and presented by the customer-facing
page (ecom key). Single-use — a token dies the moment a payment is recorded
against it, or the instant the underlying order is canceled.

---

### GET `/<invoice_id>/token?exp=<unix_ts>`

Mints a new pay-link token for the invoice. Overwrites/supersedes any
previously issued token for this invoice — only the most recently minted
token is ever valid.

**Auth:** admin key only. `403` for the ecom key (this route accepts no
`X-Pay-Link-Token`/`X-Order-Token` at all).

**Query params:**

| Param | Required | Notes |
|---|---|---|
| `exp` | ✅ | Unix timestamp (seconds). Must be in the future and within the configured max pay-link TTL (default 30 days). |

**Response `200`**
```json
{ "message": "Pay-link token issued", "data": { "pay_link_token": "1799999999.9f2c...e1" } }
```

**Response `400`** — `exp` missing/non-numeric, or out of the allowed range.
**Response `404`** — invoice or its order not found.
**Response `409`** — invoice is no longer payable (order `Canceled`, or invoice `Cancelled`/`Refunded`/`Credited`).
**Response `500`** — `PAY_LINK_TOKEN_SECRET` not configured server-side.

---

### GET `/<invoice_id>`

Read-only, narrow invoice/order/client snapshot for the pay-balance page.

**Auth:** ecom key + `X-Pay-Link-Token` header. `403` on any validation
failure — missing/malformed/expired/tampered/superseded/already-consumed
token, or an admin-key request (this route never accepts the admin key).
All failure branches return the same generic `403` — the response never
indicates which check failed.

**Response `200`**
```json
{
  "message": "Pay-link invoice retrieved",
  "data": {
    "invoice": { "invoice_number": "INV-1234", "balance_due": "45.00", "status": "Sent" },
    "order": { "order_id": "orders_abc", "allow_partial_payment": true, "status": "Payment Received" },
    "client": { "first_name": "Jane", "last_name": "Doe", "email": "jane@example.com" }
  }
}
```

---

### POST `/<invoice_id>/payments`

Charges the invoice's outstanding balance (or a partial amount, capped at
the balance due). `order_id`/`invoice_id` come from the URL/token, never
the body; `payment_method` is always hardcoded `"Online"`.

**Auth:** ecom key + `X-Pay-Link-Token` header — same validation and `403`
semantics as `GET /<invoice_id>` above.

**Request**
```json
{
  "amount": "309.00",
  "payment_source": "Helcim",
  "transaction_number": "txn_48945781",
  "total": "309.00",
  "sub_total": "300.00",
  "tax": "0.00",
  "charge_amount": "9.00",
  "discount": "0.00",
  "charge_type": "Credit Card",
  "payment_type": "Credit Card",
  "transaction_ip": "203.0.113.5",
  "payment_datetime": "2026-07-23T00:59:00",
  "status": "Completed",
  "notes": "Helcim txn 51960873",
  "transaction_gateway_detail": {
    "gateway": "Helcim", "transaction_id": "51960873",
    "date_created": "...", "status": "...", "type": "...",
    "amount": 309, "currency": "CAD", "card_type": "VISA",
    "card_number": "**** 1234", "cardholder_name": "Jane Doe",
    "approval_code": "...", "invoice_number": null, "card_token": "...",
    "avs_response": "M", "cvv_response": "M", "card_batch_id": "...",
    "customer_code": null
  }
}
```

| Field | Required | Notes |
|---|---|---|
| `amount` | ✅ | Charged amount; capped at the invoice's current balance due |
| `payment_source` | ✅ | `"Helcim"` or `"Square"` only — `400` for any other value |
| `transaction_number` | ✅ | External gateway transaction reference |
| `sub_total` | — | Amount applied to the invoice principal (excludes fee) |
| `tax` | — | Tax on this installment — always `"0.00"` in practice; invoices are taxed upfront on the original order |
| `charge_amount` | — | Convenience-fee portion of `amount`, stored for display; not itself refundable |
| `discount` | — | Always `"0.00"` for this flow |
| `total` | — | Same value as `amount`; only used internally for the balance-covered check |
| `charge_type` / `payment_type` | — | e.g. `"Credit Card"`. `payment_type` defaults to `"Credit Card"` if omitted |
| `transaction_ip` | — | Customer's resolved IP at time of charge |
| `payment_datetime` | — | ISO-8601 timestamp; defaults to server time if omitted |
| `status` | — | Defaults to `"Completed"` if omitted |
| `notes` | — | Free-text, e.g. `"<gateway> txn <id>"` |
| `transaction_gateway_detail` | — | Opaque gateway audit blob (masked card, approval code, AVS/CVV, etc.) — stored as-sent, not validated |

All fields beyond the original three are optional and backward compatible —
omitting them stores the same result as before this was added.

**Response `201`**
```json
{
  "message": "Payment recorded",
  "data": {
    "payment_id": "payments_xyz",
    "balance_due_after": "0.00",
    "invoice_status": "Paid"
  }
}
```

**Response `400`** — missing/invalid `payment_source`, `transaction_number`, or `amount`.
**Response `403`** — token validation failed, including replay of an already-consumed token (same generic shape as the read endpoint).
**Response `409`** — invoice not payable (dead order/invoice), no outstanding balance, or a duplicate `transaction_number` already recorded. Only the duplicate case carries `"code": "duplicate_transaction"` (plus `payment_id` when it belongs to this invoice's order), same shape as `POST /api/payments/create`. Replaying an already-consumed pay-link token is still a `403`.
**Response `500`** — `PAY_LINK_TOKEN_SECRET` not configured server-side.
