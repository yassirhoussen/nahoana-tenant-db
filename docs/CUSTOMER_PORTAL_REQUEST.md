# Customer portal, per tenant (Request & Design)

**Status:** Design only. Nothing is built. Written 2026-12-18.
**Scope:** one portal **per tenant**. A customer of store A has an account at store A. There is no account that spans tenants (see "Future: cross-tenant account" for the path to one).
**Consumers:** `nahoana-core-front` (the tenant storefront hosts the portal pages), `nahoana-tenant-db` (this repo, all APIs).

## Why

Today a customer has no identity in the backend. A `Client` is a record the store keeps about a buyer (created at guest checkout or by staff), and the only way a customer reaches their own data is a capability token mailed to them: the order token (shown once at creation), the pay-link token, and the derived order-view link token. There is no way to:

- sign in and see all of one's orders, invoices, payments and store credit at that store
- reorder a past order in a few clicks
- keep favorites, an address book, or saved coupons
- let a family member or colleague order or pay on one's behalf

A portal gives the store a returning-customer experience without changing how guest checkout works.

## Why per tenant (and not cross-tenant) first

nahoana-tenant-db is built on one rule: **a credential resolves to exactly one tenant, and `tenant_id` is part of every key** (`docs/MULTI_TENANCY_REQUEST.md`, roadmap principle 1 and 2). A per-tenant portal keeps that rule intact:

- the customer's token carries `tenant_id`, resolved the same way as every other credential
- both data barriers (tenant in the key, tenant check on every record read) apply unchanged
- no cross-tenant identity matching, so no risk of revealing that a person shops at another store
- each tenant is the only data controller, which keeps consent and privacy simple

A cross-tenant portal (one login for all stores) was assessed and is **not** part of this request. Its cost is roughly double and its hardest problem is identity linking and consent between tenants. See the last section for how this design leaves room for it.

## Decisions made in this design

| # | Decision | Reason |
|---|---|---|
| D1 | Portal is **additive**. Guest checkout and the three existing capability tokens keep working unchanged. | No migration, no breakage for tenants that don't enable it. |
| D2 | New credential type: **customer session**, a bearer token that resolves to `{tenant_id, account_id}`, sent together with the tenant's **ecom key**. | Mirrors how staff sessions work; the ecom key still identifies the tenant and the allowlist. |
| D3 | A customer account is identified by a **verified email** (email OTP / magic link). No passwords in v1. | Reuses the staff OTP email flow; avoids password storage and reset flows. |
| D4 | An account sees the `Client` records **of this tenant whose email equals the account's verified email**. Phone-only clients are not auto-linked in v1. | Verified mailbox ownership is the only proof we have; guest-checkout emails are unverified, so matching is only safe in this direction. |
| D5 | **Ownership is checked in every handler**, against the set of `client_id`s the account may act for (its own links plus active grants). A record outside that set returns `404`, never `403`. | There is no decorator that enforces it (same as `order_access_allowed()`); `404` avoids confirming that an ID exists. |
| D6 | The portal never returns admin response shapes. It has its own **customer-safe DTOs**. | `Client.notes` are staff notes; orders and invoices carry internal fields. |
| D7 | Checkout, payment and gateways stay where they are (the tenant storefront). Reorder produces a cart, not a payment. | Per-tenant gateways and tax; no new money flow. |
| D8 | The whole feature is behind a tenant flag **`features.customer_portal`** (off by default). Routes are default-deny and listed in a separate customer route table. | Same pattern as every other feature (`docs/TENANT_FEATURE_FLAGS_REFERENCE.md`). |

## Concepts

- **CustomerAccount**: the login identity. One per `(tenant_id, verified email)`.
- **Linked clients**: the `Client` records of the tenant with the same email, computed at sign-in and stored as `client_ids` on the account. Merged clients (`merged_into`) resolve to their primary.
- **Grant**: a household/delegate relationship inside the tenant. Account B (grantee) may act for the clients linked to account A (grantor), limited by a scope.
- **Customer scope**: reuses the existing hierarchy `read` < `pay` < `full` (`ORDER_LINK_SCOPE_HIERARCHY`). An account's own data is always `full`; a grant carries one of the three.

## Data model

All new tables are **tenant tables** (`tenant_scoped = True`, `tenant_id` in every key, created by `POST /api/platform/setup-db`). Models are typed classes (no opaque dicts); exceptions live in `src/exceptions/`, helpers in `src/utils/`.

### `CustomerAccounts`
Key `account_id`. Fields: `email` (verified, lower-cased), `first_name`, `last_name`, `phone_number`, `locale`, `client_ids` (list of linked client IDs), `address_book` (list of typed `Address`), `communication_prefs` (typed class), `status` (`active` / `disabled`), `email_verified_at`, `last_login_at`, `created_at`, `updated_at`.
GSI `EmailIndex` on `email` (lookup at sign-in; one account per email, enforced by an atomic conditional write, same approach as `TenantSlugs`).

### `CustomerSessions`
Same shape and TTL behaviour as `StaffSession` (access + refresh, rotation, revocation), keyed to `account_id`. Attempts and lockout reuse `AuthAttempt` with a `kind` of `customer`.

### `CustomerGrants`
Key `grant_id`. Fields: `grantor_account_id`, `grantee_email`, `grantee_account_id` (set on acceptance), `scope` (`read` / `pay` / `full`), `status` (`pending` / `active` / `revoked` / `expired`), `expires_at`, `created_at`, `accepted_at`, `revoked_at`.
GSIs: `GrantorIndex`, `GranteeIndex`.

### `CustomerFavorites`
Key `(account_id, item_id)`. Plus `option_id` and `created_at`. "Most ordered" is derived from order history on read, not stored.

### `DiscountRedemptions` (and a change to `Discount`)
Today discount codes are tenant-wide with no per-customer tracking. Add to `Discount`: `audience` (`everyone` default, or `clients`), `client_ids`, `max_redemptions_per_client` (nullable). New ledger table `DiscountRedemptions`, key `(discount_id, client_id)`, counted and written in the same transaction as the order that uses the code (`transact_save`). Existing discounts are unaffected (default `everyone`, no limit).
Saved coupons are `AccountCoupons` rows `(account_id, discount_id)`: a customer saves a code to a wallet; the code is still validated and applied by the existing discount engine.

### Required index on `Clients`
`Client` has **no GSI today**. Sign-in needs "all clients of this tenant with this email": add `EmailIndex` (and a one-off backfill script, same pattern as `scripts/backfill_user_claims.py`). Lower-case the email on write, and compare lower-cased.

## Authentication

1. `POST /api/me/auth/request-code` `{email}` sends a one-time code (and optional magic link) by the tenant's email sender. **Always answers the same generic `202`** whether or not an account or client exists (no enumeration). Rate limited per email and per IP (Phase 6 limits).
2. `POST /api/me/auth/verify-code` `{email, code}` verifies, creates the account on first success (linking clients, see D4), and returns `{access_token, refresh_token, expires_in}`.
3. `POST /api/me/auth/refresh`, `POST /api/me/auth/logout` (rotation and revocation like staff).
4. Lockout and attempt counting use `AuthAttempt`. OTPs are never logged or stored in plain text (same rules as staff OTP).

`check_api_key()` (`quart_app.py`) gets one more branch: ecom key + `Authorization: Bearer <customer token>` sets `Caller.kind = CUSTOMER` (new value in `src/core/security/caller.py`), `g.account_id`, and the accessible `client_ids`. The staff and platform branches are untouched. A customer token on a non-customer route, or a staff token on a customer route, is `403`. The token is signed with a **separate secret** (`CUSTOMER_TOKEN_SECRET`, no default, `500` if unset, derived per tenant like the other tenant link secrets).

Routes live in a new `CUSTOMER_ROUTES` table next to `route_roles.py`, each with its minimum scope, and in the route manifests. They are **not** added to the tenant's general ecom allowlist.

## Endpoints (all under `/api/me`, tenant flag `customer_portal`)

| Area | Endpoint | Scope |
|---|---|---|
| Auth | `POST /auth/request-code`, `POST /auth/verify-code`, `POST /auth/refresh`, `POST /auth/logout` | public (ecom key) |
| Profile | `GET /profile`, `PUT /profile` | own |
| Address book | `GET /addresses`, `POST /addresses`, `PUT /addresses/<id>`, `DELETE /addresses/<id>` | own |
| Orders | `GET /orders` (paginated, `?status`), `GET /orders/<order_id>` | read |
| Invoices | `GET /invoices`, `GET /invoices/<invoice_id>` | read |
| Payments | `GET /payments` | read |
| Store credit | `GET /credit` (balance + ledger) | read |
| Reorder | `POST /orders/<order_id>/reorder-preview` returns a cart with current prices and per-line flags (`unavailable`, `price_changed`, `option_missing`); `POST /orders/<order_id>/reorder` creates a **Draft** order from the previewed lines | full |
| Favorites | `GET /favorites` (explicit + most ordered), `PUT /favorites/<item_id>`, `DELETE /favorites/<item_id>` | own |
| Coupons | `GET /coupons`, `POST /coupons` (save by code), `DELETE /coupons/<discount_id>` | own |
| Delegation | `GET /grants` (given and received), `POST /grants` (invite by email), `POST /grants/<id>/accept`, `DELETE /grants/<id>` (revoke), `POST /grants/switch` (act for a grantor) | own |

About 28 endpoints. Pagination follows the repo standard (`parse_pagination_params`, `build_pagination`). Responses use `success_response` / `error_response`.

Existing endpoints (orders, payments, invoices) are **not** opened to customer tokens. The portal has its own handler (`src/handlers/customer_portal.py`, blueprint prefix `/api/me`) that calls the existing business logic with an ownership check, so the admin shapes and permissions stay unchanged.

## Ownership rules (the part that must not be wrong)

- `CustomerAccess` (new, `src/core/security/customer_access.py`) answers one question: "may this caller act on this `client_id` at scope S?" It returns the account's own client IDs plus those of active, non-expired grants whose scope satisfies S.
- Every `/api/me` handler loads the record **through the tenant-scoped DAO** (barrier 1 and 2 still apply) and then calls `CustomerAccess` with the record's `client_id` (orders and invoices: `order.client_id`; payments: via `payment.order_id`).
- A miss is `404`. A scope that is too low is `403 INSUFFICIENT_SCOPE` (only when the record is otherwise visible).
- The reorder endpoint requires `full`, builds lines **server-side** from the catalogue (the `_build_validated_order_item` price-trust rules apply: client-supplied prices are ignored), and never accepts the discount sentinel or a tip line from a customer token.
- A grant can never exceed the grantor's own access, can't be re-granted by the grantee, and is revoked automatically when the grantor's account is disabled.
- Disabling an account (`status = disabled`, by staff) ends its sessions at once. Order cancellation does not touch portal sessions.

## Staff-facing changes (admin console)

- Tenant setting `features.customer_portal` and a `portal` settings section (code TTL, session lifetimes, whether coupons and delegation are offered, email wording).
- Staff can see whether a client has a portal account, disable or re-enable an account, and revoke a grant (`GET/PATCH /api/customer-accounts`, MANAGER and above).
- Discount form gets `audience`, `client_ids` and `max_redemptions_per_client`.

## Cross-cutting requirements

- **Audit:** account creation, sign-in, failed lockout, grant created/accepted/revoked, coupon saved, reorder, account disabled. Writes that change access go through `audit.op(...)` in the same transaction. No code, token or OTP in any audit record.
- **Metrics and limits:** per-tenant rate limits apply (Phase 6). Add a stricter per-email limit on `request-code`.
- **Email:** new templates `customer_login_code`, `customer_grant_invite`. They use the tenant's sender and branding, escape all data, and follow the existing bilingual convention.
- **Feature flag:** `customer_portal` is added to `FeatureSettings.RULES` and to `docs/TENANT_FEATURE_FLAGS_REFERENCE.md` (the `tests/test_feature_flags_doc.py` check fails otherwise). A write that uses the feature while it is off is `403 FEATURE_DISABLED`, as for other flags.
- **Offboarding export** (Phase 7) must include the four new tables.
- **API contract:** new endpoints get a revision row in `API_CONTRACT.md` and the V2 contract is regenerated (`scripts/build_contract.py`); the user copies it to the consumer repos. `CLAUDE.md` gets a section when the work is built.

## Phasing and effort

Estimates assume one or two engineers working with Claude, backend only. Front-end work in `nahoana-core-front` is separate (about 3 to 5 weeks for the MVP, in parallel).

| Phase | Scope | Backend effort | New endpoints |
|---|---|---|---|
| P1 | Accounts, OTP sign-in, sessions, profile, address book, `Clients.EmailIndex` + backfill, flag, route table, `Caller.CUSTOMER`, isolation tests | 2 to 2.5 weeks | ~11 |
| P2 | Read: orders, invoices, payments, store credit with customer-safe DTOs and ownership checks | 1.5 to 2 weeks | ~7 |
| P3 | Reorder preview + create, favorites | 1.5 to 2 weeks | ~5 |
| **MVP = P1 to P3** | | **~5 to 6 weeks** | **~23** |
| P4 | Coupons: `Discount` audience and redemption ledger, wallet | 2 weeks | ~3 |
| P5 | Delegation (grants) | 2 weeks | ~5 |
| P6 | Admin console endpoints, offboarding export, hardening | 1 week | ~4 |
| **Full** | | **~10 to 12 weeks** | **~28** |

## Acceptance criteria

1. With the flag off, every `/api/me` route returns `403 FEATURE_DISABLED`; with it on for tenant A only, tenant B's key still gets `403`.
2. `request-code` returns the identical response and similar timing for an unknown email, a known client email and an existing account.
3. After verification, an account sees only orders, invoices, payments and credit of clients with its email in **this** tenant. A planted record belonging to another tenant raises `TenantMismatchError` and is never returned (barrier 2 proven on its own).
4. A customer token requesting another customer's `order_id` gets `404`; requesting its own with too low a scope gets `403 INSUFFICIENT_SCOPE`.
5. A customer token cannot reach any non-`/api/me` route, and a staff token cannot reach `/api/me`.
6. Reorder ignores any client-supplied price, refuses tip and discount sentinels, flags unavailable and repriced lines in the preview, and creates a Draft order.
7. A discount with `max_redemptions_per_client = 1` rejects a second use by the same client, atomically under concurrent requests.
8. A revoked or expired grant stops working immediately; a disabled grantor ends all grants it gave.
9. Disabling an account makes its next request `401`.
10. Customer-safe responses never contain staff notes, internal flags, gateway details or other clients' data (checked by a response-shape test).
11. Existing guest checkout, order token, pay-link and order-view link flows pass their current tests unchanged.

## Open questions for the owner

1. **Shared mailbox:** a family email used by several `Client` records means one account sees all of them. Acceptable, or require per-client confirmation when more than one client matches?
2. **Phone-only customers:** is SMS login in scope later (needs an SMS provider and per-tenant cost), or email only?
3. **Account creation without a prior order:** allow anyone with a verified email to create an account, or only emails already present as a `Client`?
4. **Delegation scope:** are `read` / `pay` / `full` enough, or does the business case need per-order grants (for example "this person may pay only order X")?
5. **Coupons:** are targeted coupons (`audience = clients`) needed in the first release, or is the wallet of public codes enough?
6. **Sign-in UX:** one-time code only, or also a magic link? (A link is easier but is mailed and forwardable.)

## Future: cross-tenant account

If a single login across stores is wanted later, add a thin platform layer: a global `Account` (verified email) and an `AccountLink` to each tenant's `CustomerAccount`, created only with the customer's explicit consent per store. The per-tenant accounts defined here are the building blocks, which is why they are keyed by **verified email** and why every `/api/me` handler goes through `CustomerAccess`. Read-time fan-out per tenant, one tenant context at a time, would keep the isolation rule. That work needs its own request, a linking and consent policy, and a legal review (Quebec Law 25 / PIPEDA) before any code.
