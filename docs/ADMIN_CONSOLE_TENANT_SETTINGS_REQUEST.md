# Admin Console: Tenant Settings and Login-Time Tenant Recovery (Request)

Raised 2026-12-07 by the shared admin console (`nahoana-tenant-admin`, seeded from Sweet Vanilla's `sw-admin-console`). Related: [Phase 2](multi-tenancy/PHASE_02_SETTINGS_AND_BRANDING.md) (settings), [Phase 4](multi-tenancy/PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md) (staff login), [Phase 5](multi-tenancy/PHASE_05_LOCALIZATION.md) (locale, currency, time zone). Nothing here changes `sw-db-lambda`. Where this text and the phase records differ, the records and `API_CONTRACT.md` are right; the answers are noted inline below.

## Request

The shared admin console runs as **one Lambda for every tenant**. Today, as
`sw-admin-console`, it reads every business value from its own `.env`:
branding, mail addresses, tax rate, feature flags, gateway tokens and so on.
In the shared console none of these can come from env. They must come from
the tenant's record in this backend:
- loaded **when a staff member logs in**
- reloaded when the console's cache is cold or stale

This document asks for four things:
1. A list of settings the console needs that `Tenant.settings` doesn't hold
   yet. They were added as fields of `TenantSettings`
   (`src/models/tenant_settings.py`), since unknown keys are rejected.
2. Two fields on `Tenant`: `slug` and `config_version`.
3. A way to fetch the tenant record before login (public part only), at
   login, and after login.
4. Decisions on per-tenant secrets (payment gateway tokens).

## How the console finds the tenant

The console identifies the tenant by a **path prefix**:
`https://<console host>/t/<slug>/…` (owner decision, 2026-12-07). Every console
URL carries the slug. This answers **Phase 4, Q1** with "a slug, taken from
the URL", not a subdomain. It also answers **Phase 4, Q4**: the console is
built in `nahoana-tenant-admin`, now.

The console caches each tenant's settings in memory per Lambda container. The
login cookie carries only `tenant_id`, `slug`, `config_version` and the staff
session, **not the settings**, because cookies are capped at about 4 KB.

---

## 1. Fields on the `Tenant` row

| Field | Type | Why the console needs it |
|---|---|---|
| **`slug`** (new) | string, unique, `^[a-z0-9][a-z0-9-]{1,30}$`, immutable once issued | The `/t/<slug>` URL and tenant choice at login. `table_prefix` is internal and must not appear in URLs. It may equal `table_prefix` without its trailing `_`, but it should be its own field. |
| **`config_version`** (new) | integer, incremented on every settings write | The console compares it to its cached copy and refetches when it changed. `updated_at` would also work if it is reliably bumped on every settings write. |
| `tenant_id`, `name`, `status` | existing | `status != active` means the console refuses login and every page. |

`slug` needs a lookup, because the console has the slug, not the `tenant_id`, before login. **Built (2.10):** a platform table `TenantSlugs` keyed by `slug` (not a GSI), written with a conditional put so a slug is unique atomically.

---

## 2. Settings the console reuses as they are

The console reads these existing settings keys directly, with no copy on its
side:

| Existing key | Console use (today's env var) |
|---|---|
| `store.name` | header, page title, email subjects (`TENANT_NAME`) |
| `store.email` | invoice preview contact line (hard-coded today), reply-to |
| `store.phone` | invoice and balance-reminder emails (`TENANT_PHONE`) |
| `store.website` | footer link, fallback domain (`TENANT_DOMAIN`) |
| `store.address.*` | invoice preview address (hard-coded today) |
| `tax.rate` | estimated tax in the create-order preview (`STORE_TAX_RATE`). Since Phase 5 the order summary carries `taxes[]` (one entry per tax, by delivery destination) and `currency`, so the console should show those instead. `tax.components`, `tax.regions`, `tax.ships_internationally` and `tax.international_no_tax_confirmed` are the new settings (see API_CONTRACT.md 7.22). |
| `email.sender`, `email.sender_verified` | sender for the emails the console sends itself (`MAIL_FROM`), with the shared platform sender when unset (decision 2.2) |
| `urls.shop` | base for balance-reminder pay links and order-view links (`CANONICAL_ORIGIN`) |
| `branding.logo_url`, `branding.*_color` | console header logo and optional console theme |

The console sends its own emails through SES: invoices and receipts, OTP
codes, and balance reminders. So it must follow the same rules as
`EmailService`:
- use the tenant's verified sender, or the shared platform sender with
  `store.name` as display name and `store.email` as reply-to
- never use another tenant's sender

---

## 3. New settings the console needs

Paths, types and defaults, as `TenantSettings` fields. **Every default is
the value the console uses today**, so an unconfigured tenant behaves like a
Sweet Vanilla install, minus Sweet Vanilla branding. None of these is
required.

### 3.1 Branding and email

> **Update 2026-12-21:** `branding.*` is no longer a settings section. Branding is its own record (`TenantBranding`), written only by operators, with ten more console fields, and delivered in `GET /api/tenants/current` as `branding`, `public_mode` and `branding_customized`. See [ADMIN_CONSOLE_BRANDING_CUSTOMIZATION_REQUEST.md](ADMIN_CONSOLE_BRANDING_CUSTOMIZATION_REQUEST.md). The `email.*` rows below are unchanged.
| Path | Type | Default | Today |
|---|---|---|---|
| `branding.tagline` | display str | `""` | `TENANT_TAGLINE`, email footers and console footer |
| `branding.login_hero_url` | optional url | `""` | hard-coded Sweet Vanilla image on the login page |
| `email.prep_group` | optional email | `""` (feature that sends to it is skipped when empty) | `MAIL_PREP_GROUP`, the kitchen prep address |
| `email.orders_group` | optional email | `""` (falls back to `store.email`) | `MAIL_ORDERS_GROUP`, the internal orders address |

### 3.2 Locale (coordinate with Phase 5, which plans `locales`, `currency` and `timezone`)
| Path | Type | Default | Today |
|---|---|---|---|
| `locale.timezone` | IANA zone | `UTC` (a tenant sets its own, e.g. `America/Moncton`) | not handled; "today" on the board, prep sheet and calendar is UTC |
| `locale.locales` | list of BCP 47 tags | `["en-CA"]` | `en-CA` hard-coded in dashboard and report number formatting |
| `locale.currency` | ISO 4217 | `CAD` | `SQUARE_DEFAULT_CURRENCY` |
| `locale.country` | ISO 3166-1 alpha-2 | `CA` | phone-number parsing default (`phone.js`) |
| `locale.default_region` | str | `""` | `New Brunswick` hard-coded in the delivery address form |

If Phase 5 names these differently, the console will use Phase 5's names.
What matters is that they exist on the same record.

### 3.3 Feature flags (`features.*`, all bool unless noted)
| Path | Default | Today |
|---|---|---|
| `features.customization` | `true` | `CUSTOMIZATION_ENABLED` |
| `features.partial_payment` | `false` | `PARTIAL_PAYMENT_ENABLED` |
| `features.store_credit` | `false` | `STORE_CREDIT_ENABLED` |
| `features.order_board` | `false` | `ORDER_BOARD_ENABLED` |
| `features.prep_sheet` | `false` | `PREP_SHEET_ENABLED` |
| `features.order_calendar` | `false` | `ORDER_CALENDAR_ENABLED` |
| `features.sort_order` | `true` | `SORT_ORDER_ENABLED` |
| `features.order_self_service_mode` | `pay_only` (one of `staff_only`, `pay_only`, `full_self_service`) | `ORDER_SELF_SERVICE_MODE` |

### 3.4 Feature settings
| Path | Type | Default | Today |
|---|---|---|---|
| `partial_payment.min_deposit_percent` | decimal 0–100 | `30` | `PARTIAL_PAYMENT_MIN_DEPOSIT_PERCENT` |
| `partial_payment.min_order_value` | decimal ≥ 0 | `0` | `PARTIAL_PAYMENT_MIN_ORDER_VALUE` |
| `partial_payment.prep_gate_percent` | decimal 0–100 | `0` | `PARTIAL_PAYMENT_PREP_GATE_PERCENT` |
| `partial_payment.schedule` | list of positive numbers summing to 100 | `[30, 30, 40]` | `PARTIAL_PAYMENT_SCHEDULE` (validate the sum on write) |
| `links.pay_link_expiry_seconds` | int, ≤ the backend's `MAX_*_TTL_SECONDS` | `604800` | `PARTIAL_PAYMENT_PAY_LINK_EXPIRY_SECONDS` |
| `links.order_view_expiry_seconds` | int, ≤ `MAX_ORDER_LINK_TTL_SECONDS` | `604800` | `ORDER_VIEW_LINK_EXPIRY_SECONDS` |
| `board.pickup_label` | display str | `Pickup` | `ORDER_BOARD_PICKUP_LABEL` |
| `board.delivery_label` | display str | `Home Delivery` | `ORDER_BOARD_DELIVERY_LABEL` |
| `board.swimlane_mode` | `per_market` or `pickup_delivery` | `per_market` | `ORDER_BOARD_SWIMLANE_MODE` |
| `board.default_window_days` | int > 0 | `60` | `ORDER_BOARD_DEFAULT_WINDOW_DAYS` |
| `board.show_draft_orders` | bool | `false` | `ORDER_BOARD_SHOW_DRAFT_ORDERS` |
| `board.show_completed_delivered` | bool | `true` | `ORDER_BOARD_SHOW_COMPLETED_DELIVERED` |
| `board.show_canceled` | bool | `false` | `ORDER_BOARD_SHOW_CANCELED` |
| `board.show_refunded` | bool | `true` | `ORDER_BOARD_SHOW_REFUNDED` |
| `prep_sheet.default_window_days` | int > 0 | `7` | `PREP_SHEET_DEFAULT_WINDOW_DAYS` |
| `markets.default_type` | str | `seasonal` | `MARKET_DEFAULT_TYPE` |
| `markets.default_country` | str | `Canada` | `MARKET_DEFAULT_COUNTRY` (the full name stored on a new market, unlike the ISO code in `locale.country`) |

### 3.5 Payment gateways (non-secret part)
| Path | Type | Default | Today |
|---|---|---|---|
| `payments.gateways` | list, subset of `["helcim", "square"]` | `[]` | implied by which tokens are set |
| `payments.square_environment` | `production` or `sandbox` | `production` | `SQUARE_ENVIRONMENT` |
| `payments.square_location_id` | str | `""` | `SQUARE_LOCATION_ID` |

### 3.6 Not requested (stays platform-level in the console's env)
- **Console secrets and limits:** console key, `JWT_SECRET`, CSRF and
  origin-verify secrets, AWS credentials, timeouts, cache TTLs, login rate
  limits, session and idle minutes, image and report limits.
- **Rules both sides must keep identical:** order status chains, user statuses
  and MFA options, roles, OTP expiry. If these ever become per tenant, the
  backend owns them, not the console.
- **Geocoding User-Agent:** one platform value, per decision 2.4.
- **Image storage:** the console derives `tenants/<tenant_id>/…` in one
  shared bucket, so no setting is needed.

---

## 4. Getting the tenant record: before, at and after login

### 4.1 Before login: public tenant lookup (new)
`/t/<slug>/auth/login` must show the tenant's name and logo and refuse
suspended or unknown tenants before anyone types a password.

`GET /api/tenants/public/<slug>`
- **Auth:** the console key alone. Phase 4 says the console key on its own may
  call only login, OTP, forgot/reset-password and logout. **This route must be
  added to that list.**
- **`200`:**
  `{ "tenant_id", "slug", "status", "store": { "name" }, "branding": { "logo_url", "login_hero_url", "primary_color" } }`
- **`404`** for an unknown slug. A suspended tenant returns `200` with
  `status: "suspended"`, so the console can show the right message. No other
  settings, and nothing secret.

### 4.2 Login: return the tenant with the session
Phase 4's tenant-aware `/api/users/login` takes `slug` plus email and
password. On success, in addition to the user and the staff session (claims
`tenant_id`, `user_id`, `role`, `exp`, `session_version`), the response
should include:

```json
"tenant": {
  "tenant_id": "...",
  "slug": "...",
  "name": "...",
  "status": "active",
  "config_version": 12,
  "settings": { "...every non-secret setting, defaults applied..." }
}
```

- `settings` should be **resolved**: defaults filled in and values
  validated, the same output as `get_setting_for()` per section. That way
  the console never re-implements the defaults.
- The console checks that `tenant.tenant_id` matches the URL's tenant before
  issuing its own cookie.
- The same `tenant` block on the OTP-validation response would save a second
  call when MFA is on.

### 4.3 After login: current tenant (new)
`GET /api/tenants/current`
- **Auth:** console key plus `X-Staff-Session`. The tenant is resolved from
  the session, as for every Phase 4 console call.
- **`200`:** the same `tenant` block as 4.2.
- **Used when:** a new Lambda container has no cached copy, or the
  `config_version` the console holds is older than the backend's. To make the
  second case cheap, any console call's response could carry an
  `X-Tenant-Config-Version` header. That way the console notices a change
  without polling.

### 4.4 What is never returned by 4.1–4.3
Secrets (section 5), `table_prefix`, `legacy_token_secret`,
`allow_untagged_records`, and API keys or their hashes.

---

## 5. Per-tenant secrets

| Secret | Console use | Request |
|---|---|---|
| Helcim API token (refunds) | `services/helcim.js`, on a refund only | **Answered (2.15):** SSM Parameter Store, SecureString, one parameter per tenant and gateway: `/nh/<env>/tenants/<tenant_id>/helcim`. Never in DynamoDB or tenant settings. |
| Square access token | `services/square.js`, on a refund only | Same (`.../square`). |
| Pay-link signing secret | `services/payLink.js` signs balance-reminder links that the storefront verifies | **Answered:** no per-tenant storage, and this backend never holds this secret: it is a console↔storefront secret. This backend derives its own token keys as `HMAC(master, "nahoana-tenant-token-key:" + tenant_id)` (2.D6) and its `PAY_LINK_TOKEN_SECRET` must never be shared with the console. The console and the storefront agree their derivation between themselves. |

The console reads a secret only on the server, only at the moment it's
needed. It never puts one in a page, a cookie or the login response.

---

## 6. Summary of asks

1. Add `slug` (unique, indexed, immutable) and `config_version` to `Tenant`.
2. Add the `SCHEMA` paths in section 3 (or Phase 5's names for 3.2), with
   the defaults shown.
3. Add `GET /api/tenants/public/<slug>` and allow it for the console key on
   its own.
4. Return the resolved `tenant` block from login (and from OTP validation).
5. Add `GET /api/tenants/current`, plus optionally an
   `X-Tenant-Config-Version` response header.
6. Decide where the Helcim and Square tokens live.
7. ~~Confirm the pay-link signing key derivation~~ Not this backend's secret (see section 5).
8. Record the answers to Phase 4 Q1 (slug from the URL path) and Q4
   (`nahoana-tenant-admin`, now) in the Phase 4 record.

## Acceptance criteria

- Two tenants with different `features.*`, `board.*` and branding show
  different console menus, boards and headers, using the same console
  Lambda.
- An unknown slug returns `404` from 4.1; a suspended tenant returns
  `status: "suspended"`; neither can log in.
- A settings write bumps `config_version`, and the console picks up the
  change on its next call, with no redeploy.
- No response in section 4 contains a secret or `table_prefix`.
- An unconfigured tenant with only Phase 2's required keys set gives the
  console the defaults in section 3, which match today's env defaults.

---

## Appendix: every console env var, and where it goes

This covers every variable the console reads (`src/config/env.js`,
`src/config/tenant.js`, `src/lambda.js`), plus the extras found in
Sweet Vanilla's `.test.env`. **Tenant** means a setting in this document;
**platform** means it stays in the shared console's own env.

### Feature flags: all tenant (section 3.3)
| Env var | Goes to |
|---|---|
| `CUSTOMIZATION_ENABLED` | `features.customization` |
| `PARTIAL_PAYMENT_ENABLED` | `features.partial_payment` |
| `STORE_CREDIT_ENABLED` | `features.store_credit` |
| `ORDER_BOARD_ENABLED` | `features.order_board` |
| `PREP_SHEET_ENABLED` | `features.prep_sheet` |
| `ORDER_CALENDAR_ENABLED` | `features.order_calendar` |
| `SORT_ORDER_ENABLED` | `features.sort_order` (not set in SV's `.test.env`, default on) |
| `ORDER_SELF_SERVICE_MODE` | `features.order_self_service_mode` (not set in SV's `.test.env`, default `pay_only`) |
| `FULL_SELF_SERVICE_CAPABILITY_LIVE` | **platform.** It says whether *this backend* supports `full` self-service scope, not a tenant choice. A tenant picks `full_self_service` with `features.order_self_service_mode`; the console still caps it at `pay_only` while this platform flag is off. |

### Other tenant settings
| Env var | Goes to |
|---|---|
| `TENANT_NAME` | `store.name` (existing) |
| `TENANT_PHONE` | `store.phone` (existing) |
| `TENANT_DOMAIN` | `store.website` (existing) |
| `TENANT_TAGLINE` | `branding.tagline` |
| `MAIL_FROM` | `email.sender` (existing) |
| `MAIL_PREP_GROUP` | `email.prep_group` |
| `MAIL_ORDERS_GROUP` | `email.orders_group` |
| `STORE_TAX_RATE` | `tax.rate` (existing) |
| `CANONICAL_ORIGIN` | `urls.shop` (existing) |
| `PARTIAL_PAYMENT_MIN_DEPOSIT_PERCENT`, `_MIN_ORDER_VALUE`, `_PREP_GATE_PERCENT`, `_SCHEDULE` | `partial_payment.*` |
| `PARTIAL_PAYMENT_PAY_LINK_EXPIRY_SECONDS` | `links.pay_link_expiry_seconds` |
| `ORDER_VIEW_LINK_EXPIRY_SECONDS` | `links.order_view_expiry_seconds` |
| `ORDER_BOARD_PICKUP_LABEL`, `_DELIVERY_LABEL`, `_SWIMLANE_MODE`, `_DEFAULT_WINDOW_DAYS`, `_SHOW_DRAFT_ORDERS`, `_SHOW_COMPLETED_DELIVERED`, `_SHOW_CANCELED`, `_SHOW_REFUNDED` | `board.*` |
| `PREP_SHEET_DEFAULT_WINDOW_DAYS` | `prep_sheet.default_window_days` |
| `MARKET_DEFAULT_TYPE`, `MARKET_DEFAULT_COUNTRY` | `markets.default_type`, `markets.default_country` |
| `SQUARE_ENVIRONMENT`, `SQUARE_LOCATION_ID` | `payments.square_environment`, `payments.square_location_id` |
| `SQUARE_DEFAULT_CURRENCY` | `locale.currency` |

### Tenant secrets (section 5)
| Env var | Goes to |
|---|---|
| `HELCIM_API_REFUND` | per-tenant SSM SecureString (2.15) |
| `SQUARE_API_TOKEN` | per-tenant SSM SecureString (2.15) |
| `PAY_LINK_URL_SIGNING_SECRET` | console↔storefront secret, not held by this backend |

### Platform: stays in the shared console's env
| Group | Env vars |
|---|---|
| Backend connection | `API_BASE_URL`, `X_API_KEY_ADMIN` (becomes the console key), `API_TIMEOUT_MS`, `API_MAX_RETRIES`, `API_RETRY_DELAY_MS`, `API_VERSION` |
| Console secrets | `JWT_SECRET`, `JWT_COOKIE_NAME`, `CSRF_SECRET`, `ORIGIN_VERIFY_SECRET`, `SESSION_SECRET` (unused, only checked at startup) |
| Sessions and login | `JWT_SESSION_MINUTES`, `JWT_REFRESH_THRESHOLD_MINUTES`, `IDLE_LOGOUT_MINUTES`, `ABSOLUTE_SESSION_MAX_MINUTES`, `AUTH_RATE_LIMIT_WINDOW_MS`, `AUTH_RATE_LIMIT_MAX`, `MAIL_OTP_EXPIRES_MINUTES` (must match this backend's OTP expiry) |
| AWS and images | `REGION`, `ACCESS_KEY_ID`, `SECRET_ACCESS_KEY_ID`, `S3_BUCKET_NAME` (one shared bucket, `tenants/<tenant_id>/` prefix), `IMAGE_MAX_WIDTH`, `IMAGE_WEBP_QUALITY`, `IMAGE_MAX_UPLOAD_FILE_SIZE_BYTES`, `IMAGE_MAX_UPLOAD_FILES` |
| Fetch sizes and limits | `CACHE_DEFAULT_TTL_MS`, `CACHE_CACHEABLE_PREFIXES`, `ITEM_CATALOG_FETCH_LIMIT`, `REFERENCE_LIST_FETCH_LIMIT`, `ORDER_BOARD_FETCH_LIMIT`, `REPORTS_FETCH_LIMIT`, `REPORTS_MAX_PAGES`, `REPORTS_MAX_RANGE_DAYS`, `HELCIM_TIMEOUT_MS`, `SQUARE_TIMEOUT_MS`, `HEALTH_BACKEND_PING_TIMEOUT_MS`, `ADDRESS_VALIDATION_TIMEOUT_MS`, `ADDRESS_VALIDATION_USER_AGENT` |
| Rules shared with this backend | `ORDER_CANCELABLE_STATUSES`, `ORDER_PICKUP_STATUS_CHAIN`, `ORDER_DELIVERY_STATUS_CHAIN`, `ORDER_POST_PREP_STATUSES`, `USER_VALID_STATUSES`, `USER_MFA_OPTIONS`, `DEFAULT_STATUS` |
| Deploy and runtime | `NODE_ENV`, `APP_VERSION`, `DEPLOY_TIMESTAMP` (both set by the deploy script), `ENV_FILE` (local dev only) |

### In SV's `.test.env` but not read by the console (drop them)
| Env var | Why |
|---|---|
| `HELCIM_API_TOKEN` | named only in comments; the console's refunds use `HELCIM_API_REFUND` |
| `SQUARE_APPLICATION_ID`, `SQUARE_CHECKOUT_MODE` | storefront checkout settings; the console never takes card payments |
| `NB_TAX_RATE` | this backend's old name for the tax rate (now `tax.rate`); the console reads `STORE_TAX_RATE` |
| `S3_BUCKET_PATH` | not read anywhere in the console |
