# How to create a tenant (scripts)

This page is the **how**: the files and every field. The full onboarding and offboarding recipe (who does what, required and optional steps, in order) is [HOWTO_TENANT_ONBOARDING_OFFBOARDING.md](HOWTO_TENANT_ONBOARDING_OFFBOARDING.md). Reference examples: `deploy/tenants/tenants.json` (`alpha`: home tax as a named component plus Ontario and Quebec regions; `beta`: a single rate and international delivery; `nahoana`: the operator tenant).

One command creates a tenant, its API keys and its first staff users:

```bash
python3 scripts/provision_all.py --env-file .env.test \
  --tenants-file deploy/tenants/tenants.json deploy/tenants/tenants.keys.json deploy/tenants/tenants.users.json
```

Run it from the repo root. `--env-file` picks the environment (`.env.test` = test Lambda, tables `nh_test_*`;
the prod env file = prod, tables `nh_*`). The script prints the environment, table prefix and region, lists what it
will do, and asks you to type the table prefix (`--yes` skips the question; keep the question for prod).

Re-running is safe: a tenant or user that already exists is skipped, a key already recorded is never replaced.

## Step 0. Do this once per environment, before any tenant

1. **Provision the environment secrets in advance** (see "Keys to prepare" below) and put them in the env file
   and on the Lambda (`./build_lambda.sh --build false --env_action push ...`).
2. **Create the tables**: `POST {{base_url}}/api/platform/setup-db` with the platform key and an `X-Platform-Operator: <your name>` header (the one platform call that takes the header instead of an operator bearer; every other `/api/platform` call needs an operator, see `HOWTO_PLATFORM_OPERATORS.md`)
   (`X-API-KEY: <X_API_KEY_PLATFORM>`). Idempotent. 21 tables (6 platform, 15 per tenant). The scripts refuse to
   run when a table is missing.
3. **Provision the operator tenant `nahoana` and its first two operators, before any other tenant** (once per environment). Without an operator no `/api/platform/*` call works except `setup-db`. Steps: [HOWTO_PLATFORM_OPERATORS.md](HOWTO_PLATFORM_OPERATORS.md) section 8 (the `nahoana` entry in `tenants.json` has placeholder store details to replace first; the default master user `yha` becomes its first operator). Prod: also the TODO in `docs/PROD_GO_LIVE_CONFIGURATION.md` section 8A.
4. **Before each tenant: its own sender must be added to SES and verified** (owner rule, 2026-12-22). Customer mail
   (order confirmation, update, receipt, invoice, reminder) **never leaves from the platform's shared sender**; only
   staff sign-in mail (OTP, password reset) uses it. So a tenant needs `settings.email.sender` (an address like
   `orders@theirdomain.com`, or any address on a verified domain) already verified in SES. SES console: Verified
   identities, Create identity, confirm the email or add the domain's DNS records, wait for `Verified`.
   `provision_tenant.py` / `provision_all.py` **refuse to create a tenant** with no `email.sender`, or whose sender is
   not a verified SES identity in this account and region: nothing is written, and a verified sender is recorded
   (`sender_verified: true`) from the first moment. There is no switch to skip this.
5. Make sure the Lambda's env has the same `TABLE_PREFIX` as the env file you pass to the script
   (`nh_test_` for test, `nh_` for prod). The script writes to the AWS account your shell is signed in to.

## Keys to prepare in advance

Generate every secret yourself, with at least `openssl rand -hex 128` (256 hex characters), and store them in a
password manager before you use them. Never reuse a value across test and prod, and never commit them.

| Secret | Where it lives | Generate with | Who else needs it |
|---|---|---|---|
| `X_API_KEY_PLATFORM` | env file + Lambda env | `openssl rand -hex 128` | operators calling `/api/platform/...` (each call also needs the operator's bearer token, see HOWTO_PLATFORM_OPERATORS.md) |
| `X_API_KEY_CONSOLE` | env file + Lambda env | `openssl rand -hex 128` | the shared admin console (`nahoana-tenant-admin`), same value, server-side |
| `ORDER_LINK_TOKEN_SECRET` | env file + Lambda env | `openssl rand -hex 128` | nobody (signs order-view links) |
| `PAY_LINK_TOKEN_SECRET` | env file + Lambda env | `openssl rand -hex 128` | nobody (signs pay links) |
| Tenant `admin` key | `tenants.keys.json` (git-ignored) | `echo "nk_admin_$(openssl rand -hex 128)"` | the tenant's scripts / tools |
| Tenant `ecom` key | `tenants.keys.json` | `echo "nk_ecom_$(openssl rand -hex 128)"` | the tenant's storefront |

Tenant key format: `nk_<scope>_` followed by at least 32 letters, digits, `-` or `_` (no upper limit; the
`openssl` value fits). Only the SHA-256 of a key is stored in DynamoDB, so the plaintext can't be recovered later:
keep the file. Two tenants can't share a key.

If you skip the tenant keys, `provision_all.py` generates any missing one with the same strength and **records it in
the keys file** (created 0600 if missing) before storing its hash. Pre-generating them is still the recommended way:
you know the value before the storefront is configured, and it's in your password manager, not only in a file.

## The three files

You may use one file with everything, or split as below (entries for the same `tenant_id` are merged; a value given
twice with different content is refused). Everything is checked before anything is written.

All files have the shape `{"tenants": [ {...}, {...} ]}`.

### `tenants.json`: who the tenant is

| Field | Required | Meaning and rule |
|---|---|---|
| `tenant_id` | yes | Permanent internal ID, the partition key of every record. Lowercase letters, digits, `_`, `-`; starts with a letter; 1 to 31 characters. `platform` is reserved. Never changes. |
| `name` | yes for a new tenant | Display name of the tenant (the business). |
| `slug` | no (default: `tenant_id`) | Public name in the console URL `/t/<slug>/...`; what staff type at login. Same character rules as `tenant_id`; reserved: `platform api admin t www public`. Unique across tenants. |
| `issue_keys` | no (default `admin,ecom`) | Comma-separated key scopes to issue. Only `admin` and `ecom` exist. |
| `label` | no | Text stored with each issued key (default `<scope> key, <date>`). |
| `branding` | no | The tenant's branding record: an object (all fields in the `branding` section below). Written after the keys; checked with the settings before anything is written. |
| `settings` | no | The business settings: an object (below) or a path to a JSON file. Missing required settings are reported, not refused, so a tenant can be configured in steps. |
| `keys` | no | `{scope: plaintext}`; normally in `tenants.keys.json`. |
| `users` | no | List of staff users; normally in `tenants.users.json`. |

### `settings` (inside `tenants.json`)

Values are validated like `scripts/tenant_settings.py set` (unknown keys and invalid values are refused). Money
and rates are strings or numbers. `legacy_token_secret`, `email.sender_verified` and the cache acceptance fields
can't be set from a file.

**`store`**: required for a working tenant

| Field | Required | Rule |
|---|---|---|
| `name` | yes | Shown in every email. No `<`, `>` or `"`. |
| `email` | yes | Contact email; also the Reply-To. |
| `phone`, `website` | no | `website` must be an http(s) URL. |
| `address.street_name`, `city`, `postal_code`, `country` | yes | Non-empty text. Origin for delivery distance and email footers. |
| `address.state` | no | Province/state. |
| `address.latitude`, `longitude` | yes | Numbers, -90..90 and -180..180. |

**`tax`**: how the tenant taxes its orders. Rates are fractions from 0 to 0.99 (`"0.15"` = 15%).

| Field | Meaning |
|---|---|
| `rate` | One tax rate for the store's own region. **Required unless `components` is set.** |
| `name` | Name of that tax on invoices (default `Tax`), e.g. `HST`. |
| `components` | Several named taxes for the home region, `[{"name": "GST", "rate": "0.05"}, ...]`. When present the total is their sum and `rate` is not needed. |
| `regions` | Other provinces or states of the store's country the tenant ships to: `[{"region": "QC", "components": [{"name": "GST", "rate": "0.05"}, {"name": "QST", "rate": "0.09975"}]}]`. At least one component each; no region twice (`QC`, `Quebec` and `Québec` are the same). Once any is listed, a delivery to an unlisted region is refused; with none, every in-country delivery is taxed at the home rate. |
| `delivery_taxable`, `tip_taxable` | true/false: whether delivery and tip lines are taxed. |
| `ships_internationally` | true/false: delivery to another country (no tax charged). |
| `international_no_tax_confirmed` | true/false: the tenant's written confirmation that it charges no tax on exports. **Required to be true** when `ships_internationally` is true. |

**`delivery`** (all optional, numbers >= 0): `base_price`, `per_km_price`, `max_distance_km`,
`free_delivery_threshold`, `default_price` (flat fee when geocoding fails).

**`email`** (all optional)

| Field | Meaning |
|---|---|
| `orders_group`, `prep_group` | Internal notification recipients (orders, kitchen). |
| `send_order_confirmation`, `send_order_update` | true/false switches for those emails. |
| `custom_product_subject` | Subject of custom-order inquiries. |
| `sender` | **Required.** The tenant's own From address for all customer mail, already verified in SES (Step 0, item 4): provisioning refuses an unverified one. Changing it later resets `sender_verified`; run `scripts/tenant_settings.py verify-sender` again. The shared platform sender is never used for customer mail. |

**`urls`**: `shop` (http(s) URL of the storefront; used in email links).

**`locale`**: `timezone` (IANA, e.g. `America/Moncton`, default `UTC`), `locales` (list like `["en-CA","fr-CA"]`: French and English only, the first is primary), `currency`
(ISO 4217, `CAD`), `country` (ISO 3166-1 alpha-2, `CA`), `default_region` (e.g. `NB`).

**The time zone is the tenant's clock.** Market ordering cutoffs, "a delivery date can't be in the past", the day in order and invoice numbers and the analytics' days and hours all follow it, never the server's zone and never the customer's: a customer in Vancouver ordering from a tenant in Paris is held to Paris time. Set it to where the business operates. Units are international and not configurable: km, m, cm, kg.

**`features`**: true/false for `customization`, `partial_payment`, `store_credit`, `order_board`, `prep_sheet`,
`order_calendar`, `sort_order`, `multi_category`, `inventory`, `shared_customization_groups` (the last two, off by default, allow an item in several categories and a customization group shared by several items or categories); `order_self_service_mode` is `staff_only`, `pay_only` or `full_self_service`. All the tenant's feature flags live here, none in the environment. With `partial_payment` or `customization` off, an order payload can't turn them on: `allow_partial_payment: true` and new customization selections answer `403 FEATURE_DISABLED` (the off value is harmless). `customization` and `sort_order` are on by default, the others off. One page lists every flag, its dependencies and what it gates: `docs/TENANT_FEATURE_FLAGS_REFERENCE.md`.

**`partial_payment`**: `min_deposit_percent` (0..100), `min_order_value` (>= 0), `prep_gate_percent` (0..100),
`schedule` (list of positive percentages summing to 100, e.g. `["30","30","40"]`), `due_days_before` (one entry per instalment: `"order"` = due the day the order is placed, or a number of days before the delivery / pick-up date; default `["order", 7, 2]` for every tenant), `intent_rule` (`minimum_deposit`, the default: the first payment is at least the minimum deposit and nothing exceeds the balance; or `instalment_or_balance`: every payment is the next instalment or the whole balance; checked by `POST /api/pay-link/<invoice_id>/intent` before the gateway charges, and a payment that breaks it is recorded and flagged for review). Instalment due dates and `overdue` appear on the reads only with `features.payment_due_dates`, which needs `features.partial_payment` on (settings validation refuses it otherwise).

**`inventory`** (used when `features.inventory` is on; stock per item option, see `docs/INVENTORY_MANAGEMENT_INTEGRATION_GUIDE.md`): `block_on_insufficient_stock` (default false: an order asking for more than is on hand is refused with `409`; false = warn only, the count may go negative), `low_stock_alerts` (default false: email when an option's stock falls to its threshold), `alert_email` (default: `email.orders_group`, else `store.email`), `low_stock_threshold_default` (default 5, a pre-fill for the form that turns tracking on, never enforced), `draft_hold_days` (default 7: a Draft untouched this long that holds stock is cancelled by `POST /api/orders/release-stale-drafts`), `count_signoff_by_other` (default false: when true, whoever signs off a stock count's discrepancies must not be the person who counted). The `StockMovements` and `StockCounts` tables are created by `setup-db`. The feature is off by default.

**`links`**: `pay_link_expiry_seconds`, `order_view_expiry_seconds` (whole numbers >= 1).

**Admin-console-only sections (optional)**: `board` (`pickup_label`, `delivery_label`, `swimlane_mode`
`per_market|pickup_delivery`, `default_window_days`, `show_draft_orders`, `show_completed_delivered`,
`show_canceled`, `show_refunded`), `prep_sheet.default_window_days`, `markets` (`default_type`, `default_country`).

**`payments`**: `gateways` (list), `square_environment` (`production|sandbox`), `square_location_id`. Non-secret
only: gateway credentials live in the storefront.

**`api_access`**: `ecom_allow` / `ecom_deny`, lists of `{"method": "GET", "rule": "/api/items/id/<item_id>"}`
to widen or narrow what the tenant's `ecom` key may call. Routes on the platform never-list are refused.

**`cache`**: `default_ttl`, `items_ttl`, `categories_ttl`, `markets_ttl`: seconds (0 = off, up to 60 from a file) or
`"container"`. Longer values need `tenant_settings.py set --accept-cache-risk "<name, email>"`.

**`limits`**: `admin_requests_per_minute` (admin key and staff sessions), `ecom_requests_per_minute` (storefront key),
`emails_per_day` (customer and internal emails), `staff_emails_per_day` (staff sign-in emails: one-time codes, reset codes, set-password links), `geocodes_per_day` (address lookups for delivery pricing; past it the default delivery fee applies). Whole numbers, `0` = no limit.
Over the request limit the API answers `429` with `Retry-After`. Leave `limits` out and the script stores the
platform defaults (600, 300, 500, 100, 2000); put it in to give this tenant its own numbers (the example file lists them).

**`order_number_prefix`**: 2 or 3 uppercase letters, the tenant's prefix on order and invoice numbers (`AL-261213-48213`).

### `branding` (inside `tenants.json`, beside `settings`)

Branding is **not** a settings section: it is the tenant's own record, set here at creation or later with
`scripts/tenant_branding.py`. A tenant cannot change it. Every field is optional; a tenant with no `branding` entry
reads as the defaults (and `branding_customized` stays `false`, so the console shows its own theme). Values are
checked before anything is written (unknown fields and invalid values are refused). A tenant that already exists is
skipped by provisioning: change its branding with `scripts/tenant_branding.py set`.

| Field | Rule | Default | Used for |
|---|---|---|---|
| `logo_url` | http(s) URL | none | logo in emails and the console |
| `login_hero_url` | http(s) URL | none | image on the console sign-in page |
| `tagline` | text, no `<` `>` `"` | none | email and console footers |
| `primary_color` | `#rrggbb` | `#b5581a` | headers, buttons, totals |
| `light_color` | `#rrggbb` | `#fdf0e4` | table headers, footers, rules |
| `background_color` | `#rrggbb` | `#fdf6ee` | page background |
| `accent_color` | `#rrggbb` | none | console: secondary actions, highlights |
| `surface_color` | `#rrggbb` | none | console: cards, panels, tables |
| `ink_color` | `#rrggbb` | none | console: main text |
| `sidebar_color` | `#rrggbb` | none | console: navigation background |
| `sidebar_ink_color` | `#rrggbb` | none | console: navigation text and icons |
| `logo_dark_url` | http(s) URL | none | console: logo for dark backgrounds |
| `favicon_url` | http(s) URL | none | console: browser tab icon |
| `welcome_image_url` | http(s) URL | none | console: dashboard banner |
| `font` | `system` or `inter` | none | console: font family (the console owns the CSS) |
| `preset` | 1 to 40 characters of `a-z`, `0-9`, `-` | none | informational: the palette it started from |
| `public_mode` | `generic` or `full` | `generic` | whether the sign-in page may show this look before login (`generic`: the console's default theme) |

**Emails use only the first six fields**; the rest are for the admin console. A field set to `null` is cleared (the
six with defaults cannot be cleared). A complete example:

```json
{"tenants": [{
  "tenant_id": "alpha",
  "name": "Alpha Test Bakery",
  "branding": {
    "logo_url": "https://alpha.example.test/logo.png",
    "login_hero_url": "https://alpha.example.test/hero.jpg",
    "tagline": "Baked fresh in Saint John",
    "primary_color": "#b5581a", "light_color": "#fdf0e4", "background_color": "#fdf6ee",
    "accent_color": "#2d6a4f", "surface_color": "#ffffff", "ink_color": "#3a2e28",
    "sidebar_color": "#3a2e28", "sidebar_ink_color": "#fdf0e4",
    "logo_dark_url": "https://alpha.example.test/logo-dark.png",
    "favicon_url": "https://alpha.example.test/favicon.ico",
    "welcome_image_url": "https://alpha.example.test/welcome.jpg",
    "font": "inter", "preset": "warm-orange", "public_mode": "full"
  }
}]}
```

For one tenant on the command line: `provision_tenant.py ... --branding alpha-branding.json` (a file with just the
object above). See `docs/ADMIN_CONSOLE_BRANDING_CUSTOMIZATION_REQUEST.md`.

### `tenants.keys.json`: API keys (secret, git-ignored, mode 0600)

```json
{ "tenants": [ { "tenant_id": "alpha", "keys": { "admin": "nk_admin_<hex>", "ecom": "nk_ecom_<hex>" } } ] }
```

`keys.<scope>` must start with `nk_<scope>_`. Leave a scope out and `provision_all.py` generates and records it.
Pass this file explicitly, or give `--keys-file <path>`; without it the default `deploy/tenants/tenants.keys.json`
is used (created when keys are generated).

### `tenants.users.json`: staff users

```json
{ "tenants": [ { "tenant_id": "alpha", "users": [
  { "username": "owner", "email": "owner@alpha.example", "role": "ADMIN",
    "first_name": "Ana", "last_name": "Roy", "mfa": "email" } ] } ] }
```

| Field | Required | Rule |
|---|---|---|
| `username` | yes | 3 to 64 characters, `A-Z a-z 0-9 . _ -`. Unique inside the tenant, case ignored. Used to log in. |
| `email` | yes | Unique inside the tenant, case ignored. Receives login codes. |
| `role` | no (default `ADMIN`) | `VIEWER`, `MANAGER`, `ADMIN` or `SUPER_ADMIN` (ascending). |
| `first_name`, `last_name` | no | Display names. |
| `mfa` | no (default **`email`**) | `email`, `none`, `sms`, `push`, `otp`. A `SUPER_ADMIN` always needs an emailed code. |

**Default master user.** A tenant that lists no user gets one (for the operator tenant `nahoana` this is its first operator; for any other tenant it is optional, since Nahoana operators enter a tenant through `POST /api/platform/tenants/<id>/enter` and need no account in it):

| username | email | role | first / last name | mfa |
|---|---|---|---|---|
| `yha` | `ya.nahoana+<tenant_id>@gmail.com` | `SUPER_ADMIN` | `Y.` / `A.` | `email` |

No password is chosen: each user's one-time **set-password link** is written to
`.tenant-keys/<env>/<tenant_id>-set-password.txt` (git-ignored, mode 0600; never printed; valid 24 hours). Open it
to choose a password. If it expired, use the console's "forgot password" (by tenant slug and username) to get a
new link.

## What the run does, in order

1. Loads and validates all files; checks the tables exist; stops with `nothing was written` on any problem.
2. Shows the plan; asks for the table prefix.
3. For each **new** tenant: generates the missing keys and records them in the keys file, then claims the slug,
   creates the tenant row with its settings, and stores the key hashes (`provision_tenant.py`). The platform's
   default limits (requests per minute for the admin and storefront keys, emails per day) are written into the
   tenant's `limits` settings unless its settings file sets them. Existing tenants are skipped, not changed.
4. Creates the users (`tenant_users.py from-files`); existing users are skipped.
5. Exit code 1 if anything failed; the others still run.

## After it runs

- Put the tenant's `ecom` key into the storefront's configuration and the `admin` key into its operator tooling.
- Check: `GET {{base_url}}/api/categories/list` with the tenant's `admin` key returns 200 (Postman collection:
  `postman/nahoana-tenant-db.categories.collection.json`).
- Incomplete settings: `python3 scripts/tenant_settings.py --env-file .env.test --tenant alpha validate`.
- Sender: already verified at creation. After changing `email.sender` later: `... verify-sender` (customer mail fails until it is verified again).
- Limits: `... show` lists the tenant's `limits`; change them with `set`. A tenant created before limits were stored: `... fill-defaults`.
- Settings edits: `tenant_settings.py set` writes only if the tenant is unchanged since it was read; on `changed since it was read` just run it again.
- Rotation: `scripts/tenant_keys.py` (`issue`, then `revoke` the old key); keys older than 90 days are flagged `rotation_due` (the consumers' confirmation and enforcement are a future release, `docs/FUTURE_RELEASES.md`).
- Staff sign-in and the Postman collections: [HOWTO_STAFF_AUTHENTICATION.md](HOWTO_STAFF_AUTHENTICATION.md), [HOWTO_POSTMAN.md](HOWTO_POSTMAN.md).

## Single-purpose scripts

| Script | Use |
|---|---|
| `scripts/provision_all.py` | Tenant + keys + users from files (this page). |
| `scripts/provision_tenant.py` | Tenants and keys only (`--tenant-id ...` for one, or `--tenants-file`). Records keys in `.tenant-keys/<env>/<tenant>.txt`. |
| `scripts/tenant_users.py` | `create` one user, `list`, or `from-files`. |
| `scripts/tenant_settings.py` | `show`, `set`, `validate`, `verify-sender` on an existing tenant. |
| `scripts/tenant_branding.py` | `show`, `set --file / --public-mode`, `clear` the tenant's branding record. |
| `scripts/tenant_keys.py` | `list`, `issue`, `revoke` keys (rotation). |

## Troubleshooting

| Symptom | Cause |
|---|---|
| `email.sender is required` / `is not a verified SES identity` | Add the tenant's sender (or its domain) to SES and wait for `Verified`, then put it in `settings.email.sender` and rerun. Nothing was written. |
| `These tables don't exist` | Run `POST /api/platform/setup-db` first. |
| `file not found` on a keys file | Path typo; the keys file is `tenants.keys.json` (a `.key.json` name also works). |
| `No name given for new tenant` | A new tenant needs `name`. |
| `401 Unauthorized` on an API call | The key sent isn't a stored key: wrong tenant, whitespace in the pasted key, a stale key from before the tables were recreated, or the tenant isn't provisioned in that environment. |
| `tax.international_no_tax_confirmed: required (true) when ships_internationally is set` | International delivery needs the written no-tax confirmation set to true. |
| A delivery to a province is refused | `tax.regions` is set and that province isn't listed: add it with its components. |
| `409 TENANT_VERSION_CONFLICT` / `changed since it was read` | Someone changed the tenant after it was read; run the command again. |
| Platform calls answer `401` / `403 OPERATOR_FORBIDDEN` | No operator bearer, or the user isn't an active SUPER_ADMIN of `nahoana`: see HOWTO_PLATFORM_OPERATORS.md. |
| Type the prefix prompt every time | Deliberate safety check; `--yes` skips it. |
