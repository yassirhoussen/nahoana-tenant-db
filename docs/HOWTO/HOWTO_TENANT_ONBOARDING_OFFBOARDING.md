# Tenant onboarding and offboarding recipes

The two recipes below list every step to bring a tenant in and to take it out, who or what does each step, what
information it needs, and whether it is **required (R)**, **conditional (C, only if the tenant uses that feature)**
or **optional (O)**.

**How** column: `SCRIPT` = a script in `scripts/`; `API` = a platform API call (`/api/platform/...`, platform key +
`X-Platform-Operator`); `AWS` = done by hand in the AWS account; `YOU` = a decision or a manual task of a Nahoana
operator; `TENANT` = the tenant or its consumers (storefront, admin console) do it.
Field-by-field detail of the files is in [HOWTO_CREATE_TENANT.md](HOWTO_CREATE_TENANT.md); this page is the order
and the checklist. Steps marked **(not built)** have no script or API today.

State of a tenant: `active` ⇄ `suspended`; `active`/`suspended` → `offboarding` → `deleted`
([TENANT_LIFECYCLE_DESIGN.md](../multi-tenancy/TENANT_LIFECYCLE_DESIGN.md)).

---

## Onboarding recipe

### Part 0. Once per environment (test, prod), before the first tenant

Not repeated for each tenant. Full list: [PROD_GO_LIVE_CONFIGURATION.md](../PROD_GO_LIVE_CONFIGURATION.md).

| # | Step | How | |
|---|---|---|---|
| 0.1 | Generate and store the environment secrets (`X_API_KEY_PLATFORM`, `X_API_KEY_CONSOLE`, `ORDER_LINK_TOKEN_SECRET`, `PAY_LINK_TOKEN_SECRET`) in the env file and on the Lambda | YOU + `build_lambda.sh --env_action push` | R |
| 0.2 | Create the tables: `POST /api/platform/setup-db` | API | R |
| 0.3 | Give the shared admin console `X_API_KEY_CONSOLE` | TENANT (console) | R |
| 0.4 | Apply the offboarding bucket policy (needed for offboarding, not for go-live) | AWS | C |
| 0.5 | Apply the CloudWatch alarm stack | AWS | O |

### Part 1. Information to collect from the tenant

Collect all of it **before** step 2; most is typed into the files in step 3.

| Information | R / C / O | Goes into | Note |
|---|---|---|---|
| Business name | R | `name` | Shown in the admin console and in emails. |
| `tenant_id` (permanent internal id, lowercase letters/digits/`_`/`-`, starts with a letter, 1 to 31 characters) | R | `tenant_id` | **Never changes.** It is the partition key of every record. |
| Console name (`slug`), the name staff type at login | O | `slug` | Default: the `tenant_id`. Unique; changeable later. |
| Order-number prefix, 2 or 3 capital letters | O (recommended) | `settings.order_number_prefix` | Default `NH`; give each tenant its own so order numbers are recognizable. |
| Store contact email | R | `settings.store.email` | Also the Reply-To of every email. |
| Store name as customers see it | R | `settings.store.name` | |
| Store address: street, city, postal code, country | R | `settings.store.address` | Origin for delivery distance. |
| Store **latitude and longitude** | R | `settings.store.address` | The script does not look it up: you supply the numbers. |
| Tax: rate (e.g. `0.15`) or named components | R | `settings.tax` | |
| Other provinces/states it ships to, with their tax | C | `settings.tax.regions` | Required for each province it ships to. |
| Ships internationally (no tax) | C | `settings.tax.ships_internationally` | Needs the tenant's written confirmation (`international_no_tax_confirmed`). |
| Timezone, languages (French/English), currency, country, default province | C | `settings.locale` | Defaults are UTC, `en-CA`, CAD, CA: **required in practice** for any tenant outside New Brunswick time and English. |
| First staff user: username, email, first and last name, role | R | `users` | Usually the tenant's ADMIN. No password is chosen here (step 5). |
| Its own sender address (e.g. `orders@theirdomain.com`) | **R** | `settings.email.sender` | Added to SES and **verified before the tenant is created** (step 3). Customer mail never goes from the platform sender; provisioning refuses a tenant without a verified sender. |
| Order and kitchen notification emails | O | `settings.email.orders_group`, `prep_group` | Default: the store contact email. |
| Its own storefront URL | C | `settings.urls.shop` | Used in email links. Default: the shared storefront. |
| Delivery pricing (base, per km, max distance, free-over, fallback fee) | O | `settings.delivery` | Defaults exist. |
| Online payments: gateway (Helcim or Square), account details | C | `settings.payments` + secret in SSM (step 8) | Credentials never go in settings or files. |
| Deposits / partial payment rules | O | `settings.partial_payment`, `features.partial_payment` | |
| Feature switches, self-service mode, board labels, prep sheet | O | `settings.features`, `board`, `prep_sheet`, `markets` | |
| Logo, colours, tagline, login image, console theme | O | the tenant's own branding record (`branding` in the tenant file, or `scripts/tenant_branding.py`) | Defaults exist. Only Nahoana sets it; `public_mode` decides whether the sign-in page shows it before login. |
| Link lifetimes (pay link, order view link) | O | `settings.links` | Default 7 days each. |
| Request and email limits | O | `settings.limits` | Platform defaults are stored for you (600 / 300 per minute, 500 / 100 emails and 2000 address lookups a day). |
| Which storefront routes its key may call | O | `settings.api_access` | |
| Catalogue: categories, items, options, discounts, markets | O for setup, R to sell | the admin console or `seed_from_csv.py` | Not part of provisioning. |

### Part 2. The steps

| # | Step | How | | Needs / result |
|---|---|---|---|---|
| 1 | Decide `tenant_id`, `slug` and the order prefix | YOU | R | `tenant_id` can't be changed later. |
| 2 | Generate the tenant's `admin` and `ecom` keys in advance (`echo "nk_admin_$(openssl rand -hex 128)"`) and put them in a password manager | YOU | O (recommended) | If skipped, step 4 generates them and records them in `tenants.keys.json`. |
| 3 | **First add the tenant's sender to SES and verify it** (address or domain, wait for `Verified`), then write the files: `tenants.json` (id, name, slug, settings), `tenants.keys.json` (secret, git-ignored), `tenants.users.json` | YOU | R | Required fields are in Part 1. |
| 4 | **Run** `scripts/provision_all.py --env-file <env> --tenants-file <the three files>` | SCRIPT | R | Checks everything first, then in one run: claims the slug, creates the tenant row and settings, stores the **hashes** of the keys, stores the default limits, creates the users, writes each user's **set-password link** to `.tenant-keys/<env>/<tenant_id>-set-password.txt` (valid 24 hours). Re-running skips what exists. Asks you to type the table prefix. |
| 5 | Give the first admin their set-password link through a secure channel (or create the user with `tenant_users.py ... --send-email`) | YOU | R | After 24 hours the staff use "forgot password". |
| 6 | Check completeness: `scripts/tenant_settings.py --tenant <id> validate`; fix with `set --file` | SCRIPT | R | Reports every missing required setting. |
| 7 | Changing the sender later: set the new `email.sender`, verify it in SES, run `tenant_settings.py verify-sender` | AWS + SCRIPT | C | Until verified, the tenant's customer mail fails (it never uses the platform sender). The first sender is verified at creation (step 3). |
| 8 | Online payments: store the gateway credentials as an SSM SecureString `<test SSM prefix>/<tenant_id>/<gateway>` (test) or `<prod SSM prefix>/<tenant_id>/<gateway>` (prod); set `payments` settings | AWS + SCRIPT | C | Only if the backend must read them (otherwise the storefront holds them). |
| 9 | Hand over to the consumers: the **`ecom` key** and the API base URL to the storefront; the **slug** to the admin console (staff log in at `/t/<slug>`); the **`admin` key** only to the tenant's own tooling, if any | TENANT | R | The `ecom` key goes in the storefront's configuration, never in code. |
| 10 | Load the catalogue (categories, items, discounts, markets) | TENANT (console) or SCRIPT `seed_from_csv.py` | R to sell | |
| 11 | Smoke test: `GET /api/categories/list` with the `admin` key returns `200`; staff login with the one-time code; create a test order and payment; confirm the confirmation email arrives | YOU | R | Postman collection and `scripts/postman_env.py`. |
| 12 | Nahoana access: nothing to create. An operator enters the tenant with `POST /api/platform/tenants/<id>/enter` (see `HOWTO_PLATFORM_OPERATORS.md`); no per-tenant Nahoana account is needed. The default `yha` account from step 4 is optional and may be left out | API | O | Decision taken: Option B |
| 13 | Go live | YOU | R | **(not built)** there is no gate: a tenant is `active` the moment step 4 runs. A `pending` state is proposed. |
| 14 | Watch it: the platform alarms cover it; a per-tenant dashboard is **(not built)** | AWS | O | |

### Not automated today (onboarding)

- Creating a tenant through the API (only the scripts do it).
- Looking up latitude and longitude from the address.
- Delivering the set-password link and the keys to the right people.
- A `pending` state and a go-live gate.
- Per-tenant dashboard and alarm routing.

---

## Offboarding recipe

Two kinds: **planned** (the tenant leaves) and **emergency** (leaked key, abuse, non-payment: suspend first).

### Part 1. Information to have

| Information | R / C / O | Why |
|---|---|---|
| `tenant_id` | R | Every call names it; `delete` needs it typed again as confirmation. |
| Reason and who decided | R | Recorded in the audit log (`reason`) and in your operator name header. |
| An operator account (SUPER_ADMIN of the `nahoana` tenant) and its bearer token | R | Every platform call except `setup-db` needs it besides the platform key. `setup-db` takes the `X-Platform-Operator: <name>` header. |
| Whether the tenant wants a copy of its data | C | See step 6. |
| Which external things the tenant has: own SES sender, gateway credentials in SSM, own domain, storefront | C | Step 7. |

### Part 2. The steps

| # | Step | How | | Result |
|---|---|---|---|---|
| 1 | Decide and record: reason, date, who approved. Tell the tenant what happens and when (stop date, 90-day retention) | YOU + TENANT | R | |
| 2 | Settle money and open work: unpaid or open orders, pending refunds, store credit | TENANT + YOU | C | **(not built)** nothing checks this; the export contains whatever is open. |
| 3 | Emergency only: `POST /api/platform/tenants/<id>/suspend` (keys stop within 60 s, staff at once); revoke leaked keys: `POST .../keys/<key_id>/revoke` | API | C | Reversible with `reactivate`. |
| 4 | Take the tenant's consumers off: the storefront stops sending its `ecom` key, the tenant's tooling stops using its `admin` key | TENANT | R | Otherwise their calls start returning `401` after step 5. |
| 5 | **Offboard:** `POST /api/platform/tenants/<id>/offboard` (body `{"reason": "..."}`) | API | R | Writes the export to the private bucket (`s3://nahona-db-tenant-offboarding/tenants/<id>/<time>/`), **only then** stops the tenant (status `offboarding`; keys and staff refused), sets `delete_after` = today + 90 days. If the export fails, nothing changes (`502`). |
| 6 | Check the export: the answer's `export_location` holds one file per table, `_tenant.json` and `manifest.json` (items, bytes, SHA-256 per table) | YOU | R | Compare the item counts with what you expect. |
| 7 | Give the tenant a copy of its data, if it asks | YOU | C | **(not built)** an operator downloads the folder and sends it by a secure link. The users file holds password hashes: remove it from a copy that leaves Nahoana. |
| 8 | Remove what lives outside the database: the tenant's own SES identity, its gateway credentials in SSM (`<test SSM prefix>/<id>/...` or `<prod SSM prefix>/<id>/...`), the entries in the storefront and console configuration, the local Postman environment | AWS + TENANT | C | **(not built)** no script; a tenant file entry in `deploy/tenants/` should also be removed. |
| 9 | Retention: wait 90 days. `reactivate` cancels the offboarding at any time before deletion | YOU | R | **(not built)** nothing reminds you when `delete_after` arrives. |
| 10 | **Delete:** `POST /api/platform/tenants/<id>/delete` with `{"confirm": "<tenant_id>"}` | API | R | Allowed only when the status is `offboarding`, `delete_after` has passed, and the export's manifest is still in the bucket. Deletes its records, API keys and staff sessions. The registry row stays as `deleted` with its settings cleared; the slug stays claimed. Irreversible. |
| 11 | Verify: `GET /api/platform/tenants/<id>` shows `deleted`, the answer to step 10 lists the counts deleted per table | YOU | R | |
| 12 | Afterwards: how long the export stays in the bucket, and who may read it | YOU | R, **undecided** | No lifecycle rule exists (question 7.Q6). |

### What is kept after deletion

The platform audit log (who offboarded and deleted it, when, with which operator), the registry row (`tenant_id`,
name, slug, dates, no settings), and the export in the bucket. Everything else is gone.

### Not automated today (offboarding)

- A pre-check for open orders and unpaid balances.
- Removing the tenant from external systems (SES, SSM, consumers' configuration).
- A reminder at day 90 and an automatic deletion (deliberately manual).
- Preparing a data copy for the tenant.
- A rule for how long the export is kept.
