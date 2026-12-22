# Questions for the DB team (nahoana-tenant-db)

**Status (2026-12-22): answered, deployed to `test-nahoana-tenant-db`; prod not deployed. Contract `API_CONTRACT_V2.md` is now `V2-0.0.10` (this file was first written against V2-0.0.7).** Every question and request below carries a DB team answer; the owner still has to confirm the answers and fill the two open `[ ]` items at the end (fonts, replies to the branding proposals). What changed since the first draft: V2-0.0.8 (settings read, `period-report`, `market_id`, invoice search, `user-events`), V2-0.0.9 (`email.sender` readable by VIEWER and MANAGER), V2-0.0.10 (invoice and balance-reminder email routes, R6). Code: commit `6e5cb22` (routes, sender rule) and `46f1a03` (test-tenant setup), deployed 2026-12-22.

Before sending, the owner fills the two `[ ]` items at the end (fonts, branding replies). Nothing in this file contains keys, ARNs or URLs; environment details stay in `.deploy.env`.

## Context

We are moving the admin console to V2 as one shared Lambda serving all tenants at `https://tenants.admin.nahoana.com/t/<slug>/...`. We test against `test-nahoana-tenant-db`; the prod DB answers `502` until its code is live, which we know and expect. Question 3 blocks us earliest. The others can wait for your normal turnaround.

## Already answered by your docs (no reply needed, listed so you can correct us)

| We asked ourselves | We found |
|---|---|
| Can a staff session mint pay-link tokens? | Yes, MANAGER or above, or the tenant admin key (overview, pay-link flow step 1). |
| Can a staff session add an `item_id: "discount"` line? | Yes, a signed-in staff session or the tenant admin key; never the storefront key or an order-view token. |
| Pay-link and `discount` wording | Fixed in V2-0.0.7 (contract and `pay_link_management.md`). We pinned V2-0.0.7 at first; the current contract is V2-0.0.10. |
| Is there an `include_options` parameter? | No, and none is needed: each item already carries `options[]` and `customization_groups[]` (see R4; please confirm on a tenant that has items). |
| Where do gateway tokens live, and are they the refund tokens? | SSM SecureString, decision 2.15. **Updated 2026-12-21 by the owner:** the prefix is per environment, test `/nahoana-test-tenants/<tenant_id>/<gateway>` and prod `/nahoana-tenants/<tenant_id>/<gateway>` (see question 4), replacing `/nh/<env>/tenants/...`. Whether the token may refund is a gateway-side permission the DB cannot see: see question 4. |

If any of these is wrong, please say so.

## Questions

Phase numbers refer to our migration plan (`docs/multi-tenants/PHASE_NN_*`). "Blocks" says what we cannot finish without the answer.

### 1. Page size (Phase 4)
The contract says the default is 20 and the maximum "normally 100", set by the tenant's pagination settings. The console asks for `limit=200` today.
- Does `limit=200` clamp silently, or answer `400 VALIDATION_FAILED`?
- What are the real default and maximum on the test tenants?

**DB team answer (2026-12-21).** `limit=200` clamps **silently**; there is no `400`. The maximum is the platform setting `MAX_PAGE_SIZE` (default **100**), the default page is **20**, and `limit=0` becomes `1`. The contract's wording "set by the tenant's pagination settings" is wrong: it is one platform value, not per tenant. We called `GET /api/items/list?limit=200` on `test-nahoana-tenant-db` with alpha's key: `pagination.limit` came back `100`. Page with `next_cursor`. Raising the maximum is one environment variable on the function, but filtered lists scan the whole table, so a bigger page costs more; we would not go above 100 without a reason. We will fix the contract text.

### 2. Invoice and balance-reminder email (Phase 8)
V2 has no route that emails an invoice or a balance reminder. The console sends both itself today (SES, from the tenant's sender).
- Is an email route planned?
- If not, may the console keep sending them through SES using `settings.email.sender`, and does that require `sender_verified`?

**DB team answer (2026-12-22, replaces the 2026-12-21 one).** **Built (R6), contract `V2-0.0.10`, deployed to the test function.** `POST /api/invoices/<id>/send` and `POST /api/invoices/<id>/send-balance-reminder`; see R6 and `docs/INVOICE_EMAIL_ROUTES_REQUEST.md` (section "Implementation"). Owner rules that apply: customer mail **never** uses the platform's shared sender; every tenant has its own `settings.email.sender`, added to SES and verified **before the tenant is created** (provisioning refuses otherwise and records `sender_verified: true`); the only mail from the shared sender is staff sign-in mail (OTP, password reset, set-password). So the console no longer sends invoice mail itself: it calls the two routes. Until it switches, any interim send must come from `email.sender` only when `email.sender_verified` is true, never from a shared address; both fields are readable by VIEWER and MANAGER on `GET /api/tenants/current/settings` (question 3).

### 3. Reading tenant settings from a staff session (Phases 3 and 8) **blocking**
`GET /api/tenants/current` returns `branding`, `features`, `locale`, `store`, `name`, `slug`, `status`, `config_version` and `support_access`. It does not return the sections the console needs to replace its environment variables:

| Section | Console use today |
|---|---|
| `payments` (gateways, Square environment, location id) | which online refunds are offered |
| `email` (sender, orders and prep groups, confirmation flags) | email sender and recipients |
| `board`, `prep_sheet`, `markets` | board, prep sheet and market defaults |
| `partial_payment`, `inventory`, `links` | deposit rules, stock rules, link expiry |
| `delivery` | delivery wording and checks |
| `tax` | not needed (we show server totals), useful as a read-only section |

How should a staff session read them? Options we can work with: add them to `tenants/current`, or add `GET /api/tenants/current/settings`. Which sections are readable at VIEWER and which only at ADMIN? `config_version` should change on every settings write so we can refetch.

**DB team answer (2026-12-21, updated).** **Built.** `GET /api/tenants/current/settings` (VIEWER and above, or the tenant admin key). `GET /api/tenants/current` is unchanged. One answer, `{config_version, settings: {...}}`, sections filtered by the caller's role:

| Section | VIEWER and MANAGER | ADMIN session or tenant admin key |
|---|---|---|
| `tax`, `delivery`, `partial_payment`, `inventory`, `links`, `board`, `prep_sheet`, `markets` | read | read |
| `payments` (gateways, Square environment and location id; never a secret) | read | read |
| `email` (sender, `sender_verified`, orders and prep groups, confirmation flags) | no | read |
| `urls`, `api_access`, `cache`, `limits` | no | read |

`config_version` changes on **every** tenant save, and every response carries it as `X-Tenant-Config-Version`, so refetching on a change works as you describe. Contract V2-0.0.8 (the `email.sender` rows: V2-0.0.9, deployed 2026-12-22), tests in `tests/test_staff_auth.py`. **Deployed to `test-nahoana-tenant-db` on 2026-12-21** (commit `acd0545`; checked live with alpha's key: 14 sections). Prod is not deployed.

### 4. Parameter Store access (Phase 8)
The console will read `/nh/<env>/tenants/<tenant_id>/helcim` and `.../square` only at refund time, with a short in-memory cache keyed by tenant. Its Lambda role will get read-only `ssm:GetParameter` on `/nh/<env>/tenants/*` and `kms:Decrypt`.
- Which KMS key encrypts these parameters?
- Who creates and rotates them? Is there an existing script we should use?
- Do you want the console role limited further than the `tenants/*` prefix?

**DB team answer (2026-12-21, updated with the owner's decision).** **Parameter prefixes (replacing `/nh/<env>/tenants/...`):**

| Environment | Parameter ARN prefix | Parameter name |
|---|---|---|
| test | `arn:aws:ssm:<region>:<account>:parameter/nahoana-test-tenants` | `/nahoana-test-tenants/<tenant_id>/helcim` and `.../square` |
| prod | `arn:aws:ssm:<region>:<account>:parameter/nahoana-tenants` | `/nahoana-tenants/<tenant_id>/helcim` and `.../square` |

The console role gets read-only `ssm:GetParameter` on **its own environment's** prefix only (`.../parameter/nahoana-test-tenants/*` for test, `.../parameter/nahoana-tenants/*` for prod, never both), plus `kms:Decrypt`. The `<tenant_id>/<gateway>` part of the name is our assumption from the old layout; tell us if you want it different. **KMS key:** none is chosen in this repo. **Owner decision still needed:** the account's default `aws/ssm` key, or a customer-managed key; with a customer-managed key, add the key ARN to `kms:Decrypt` with the condition `kms:ViaService = ssm.ca-central-1.amazonaws.com`. **Creation and rotation:** no script exists; an operator writes the SecureString by hand. We can add a small operator script (`put` and `rotate` per tenant and gateway) if you want one. **Refunds:** the DB never reads these parameters, so we cannot say whether the stored token may refund; that is a gateway-side permission (Helcim API token). If a refund-capable token must be separate from the storefront's, we would add a second name (for example `helcim_refund`).

### 5. Test tenants (Phase 0)
Some tenants already exist on `test-nahoana-tenant-db`. For isolation tests we need two with different settings.
- Which slugs are live on the test function? (Your deploy files list `alpha-bakery`, `beta-bakery`, the operator tenant `nahoana` and three e2e tenants; the contract examples use `a`.)
- For each: one user per role (VIEWER, MANAGER, ADMIN) and how we get the first password.
- One tenant with `partial_payment`, `inventory` and `store_credit` on, one with all three off.
- The console key works on `GET /api/tenants/public/<slug>` for both.

**DB team answer (2026-12-21).** Live on `test-nahoana-tenant-db` (read from its tenants table): `alpha-bakery`, `beta-bakery`, `e2e-bakery`, `e2e-clothing`, `e2e-brewery`. The slug `a` appears only in the contract's examples (recorded from tests); it is not live. **There is no operator tenant (`nahoana`) on the test function yet**, so question 6's `enter` flow cannot be tried there until we create it.
- **Users:** every live tenant has VIEWER, MANAGER and ADMIN users, all active (alpha has two ADMINs). **First password:** nobody chooses one; `scripts/tenant_users.py` writes a set-password link to `.tenant-keys/test/<tenant_id>-set-password.txt` (mode 0600, valid 24 hours) and never prints it; we hand the file over by a private channel, not by email unless `--send-email` is used.
- **Flags:** **not yet as you asked.** Both alpha and beta currently have `partial_payment` on, `inventory` off and `store_credit` off. We will set alpha to all three on and beta to all three off (a settings write on the test tables, then your tests see `config_version` move). Please confirm and we do it today.
- **Branding:** deployed on the test function. alpha has all 17 fields and `public_mode: "full"`; beta has 15 fields and `public_mode: "generic"`; both have `branding_customized: true`. `GET /api/tenants/public/alpha-bakery` and `/beta-bakery` answer `200` with the console key alone (alpha shows branding, beta `branding: null`); an unknown slug is `404`.

### 6. How Nahoana support staff enter a tenant through the shared console (Phase 5)
`POST /api/platform/tenants/<tenant_id>/enter` opens a staff session in the tenant for a signed-in Nahoana operator, as a support entry with role SUPER_ADMIN and no user record in the tenant. The contract lets it be called with the platform key **or the console key**, plus an operator bearer token. So the console can call it without holding a platform key. What we do not know is how an operator gets an operator token inside the console.
- Is there an operator sign-in the console can use (a console-key route, or only the platform key)? Or should the tenant management console call `enter` and hand the operator over to us?
- If a handoff, what do you recommend: a one-time code the console exchanges, or the `access_token` itself in a redirect? We would rather not put a bearer token in a URL.
- How does the console recognise a support session afterwards (the `platform_staff` flag on audit events suggests there is one)? We want a visible "Nahoana support session" banner and the read-only state for suspended tenants.
- May a support session do everything SUPER_ADMIN can, including user management and overrides, or are some routes closed to it?

**DB team answer (2026-12-21).** - **Operator sign-in.** An operator is a SUPER_ADMIN user of the operator tenant and signs in through the **normal** `POST /api/users/login` with the operator tenant's slug (console key); SUPER_ADMIN always needs the emailed code (`verify-otp`). The resulting bearer token is what `POST /api/platform/tenants/<id>/enter` needs, together with the console key (`list`, `get` and `enter` accept the console key; every other platform route needs the platform key). So the shared console can run the whole flow without holding a platform key.
- **Handoff.** `enter` answers with a **new tenant `access_token`** (30 minutes, `STAFF_SESSION_MINUTES`), `read_only` and the user. If the shared console makes the call, it just keeps the token in its encrypted cookie: no URL, no handoff. A separate tenant management console should not put that token in a URL; a one-time code that the shared console exchanges is **not built**. If you need it, it is a small addition (code stored hashed with a 60-second expiry, exchanged once); we recommend it over a redirect with the token.
- **Recognising a support session.** The entered user has `role: SUPER_ADMIN`, `username` = the entry id (for example `nahoana-support`), `user_id` starting `platform:`, and the answer carries `read_only: true` when the tenant is suspended or offboarding. `GET /api/tenants/current` lists `support_access` (the entries that can enter). Audit events inside the tenant mark the actor kind `PLATFORM_OPERATOR`. A dedicated "support session" flag on every response is not exposed today; say if you need it and we add it to the session answer.
- **What a support session may do.** Everything SUPER_ADMIN can in that tenant, including user management and overrides. Only one route is closed to it: `POST /api/users/update-password`, because an entered session has no account in the tenant. When the tenant is not `active` the session is read-only (writes are `403 TENANT_READ_ONLY`; only sign-out and token refresh stay open). Every action is recorded with the operator's username in the tenant's audit log and the platform audit log. The operator tenant itself cannot be suspended, offboarded or deleted.

### 7. Rate limits and the public lookup (Phases 1, 4 and 10)
The contract gives each tenant 600 requests a minute for "the admin key and staff sessions together".
- Do console-key calls carrying a staff session count in that bucket, so all of one tenant's staff share 600 a minute? A busy day with a dozen staff plus fan-out calls could reach it. Is the limit per tenant, per user or per IP?
- Do responses carry the remaining quota (for example `X-RateLimit-*`)? We will back off on `429` with `Retry-After` either way.
- `GET /api/tenants/public/<slug>` runs for every first request to a workspace. Is it throttled per IP, and may the console cache an unknown-slug `404` briefly (we plan about 60 seconds) to protect you from scans?
- Is the session token bound to the client IP or `User-Agent`? We forward `X-Client-IP` and the browser's `User-Agent`; please say if a change between calls invalidates a session. What is the maximum token length? It sits in an encrypted cookie.

**DB team answer (2026-12-21).** - **Counted against 600?** Yes, per **tenant**: staff sessions and the admin key share one bucket per tenant per minute (the storefront key has its own, 300 by default). It is not per user or per IP. A dozen staff plus fan-out can reach it; the numbers are stored per tenant (`limits.admin_requests_per_minute`) and an operator can raise them with `scripts/tenant_settings.py`.
- **Headers.** `429` carries `Retry-After`; there are **no** `X-RateLimit-*` quota headers.
- **Public lookup.** `GET /api/tenants/public/<slug>` is **not** counted or throttled by the DB (it has no tenant until it resolves one). Caching an unknown-slug `404` for about 60 seconds is fine; note that a tenant created inside that window looks unknown for up to that long.
- **Session token.** It is **not** bound to the client IP or the `User-Agent`; `X-Client-IP` is used only for the sign-in throttle. The token is `secrets.token_urlsafe(32)`, **43 characters**; only its hash is stored.

### 8. Images (Phase 8)
Item and category records carry an `images` array of free-form JSON, and there is no upload route. Today the console re-encodes uploads and stores them in S3, then saves the URLs.
- What shape do you expect in `images[]` (object keys, URL only)?
- Will the DB restrict image URL hosts (as you proposed for branding), so we know which origin to publish under? We plan one bucket with `tenants/<tenant_id>/items/...`.
- Offboarding: your export and deletion cover records. We will delete the console-stored files for an offboarded tenant ourselves. Please tell us how we learn that a tenant was deleted (an event, or a poll of `status`).

**DB team answer (2026-12-21).** - **Shape of `images[]`.** The record is `{url, image_id, sort_order, status}`, with `image_buffer` as a legacy field that should stay empty (do not store image bytes in the table). Send `url` (https), `sort_order` (integer) and `status`; `image_id` is generated if omitted.
- **Host restriction.** **Not today.** The DB does not restrict image hosts on items or categories. A restriction like branding's (https, listed origin, path `/tenants/<tenant_id>/...`) is deferred; your plan of one bucket with `tenants/<tenant_id>/items/...` fits it, and we would publish the allowed origin list as a deployment setting.
- **Offboarding.** There is **no event or webhook**. The DB's export and delete cover records only. The console learns by `GET /api/platform/tenants/<id>` (console key plus an operator token, `status` is `active`, `suspended`, `offboarding` or `deleted`), or, better, the tenant management console is the one calling `offboard` and `delete`, so it can trigger your file cleanup in the same step. Staff calls to a stopped tenant answer `TENANT_SUSPENDED`.

### 9. Moving Sweet Vanilla (Phase 10)
- **Login.** Sweet Vanilla staff sign in by email today. V2 signs in by `username`. Do you create usernames in the migration, and may sign-in also accept the email as the username?
- **Passwords and MFA.** Can password hashes and MFA settings be imported, or does every user get a set-password email on day one?
- **Existing links.** Pay links and order-view links already emailed to customers were signed by the old console and storefront. Will they keep working after the move, or must we re-send them? Which old tokens does the DB accept, if any?
- **Rollback.** Can the old console and the new one use the same tenant data in parallel for the two-week fallback, or is rollback a restore?
- **Dry run.** Can you load a copy of Sweet Vanilla's data into a tenant on the test function for a timed rehearsal?
- **Prod date.** The prod DB returns `502` until its code is live. What date should we plan against?

**DB team answer (2026-12-21).** 
- **Login.** V2 signs in by `username` only (case-insensitive); signing in with an email is **not supported**. The migration (not written yet) would create usernames; we suggest the email address's local part, with a numeric suffix on a clash, and users are told their username in the set-password email.
- **Passwords and MFA.** We recommend **not** importing hashes: every user gets a set-password email on day one (`tenant_users.py`, with `--send-email`). Importing would only work if the old hash format is identical and is a separate decision; MFA is a per-user setting (`email` or `none`) and can be set during the copy.
- **Existing links.** The tenant flag `legacy_token_secret` makes the DB verify tokens with the raw master secret, so links already sent keep working **if** `ORDER_LINK_TOKEN_SECRET` and `PAY_LINK_TOKEN_SECRET` equal the old backend's. How those secrets are shared safely is still open (Phase 10, 10.Q4), and the invoice's `active_pay_link_exp` and the order's link expiry must be copied with the data.
- **Rollback.** The decided design (10.4) is a **copy** into `nh_<prefix>_…` tables; `sw-db-lambda`'s tables stay untouched. So the two stacks do **not** share live data: orders taken on the new side after cut-over are not on the old side. Rollback is "go back to the old stack", losing, or re-keying by hand, what was written since. A two-week parallel run on the same data is not possible with this design.
- **Dry run.** Yes, once the copy script exists (it does not yet): load a copy into a tenant on the test function and time it.
- **Prod date.** Not ours to give: this is the owner's decision (also 10.Q1). The prod DB code and tables are not deployed; the checklist is `docs/PROD_GO_LIVE_CONFIGURATION.md`.

### 10. Test-tenant setup we need from you (Phase 0, decision D11)
Read-only check of `alpha-bakery` and `beta-bakery` on the test function (2026-12-21) shows both with `partial_payment` on and `inventory` and `store_credit` off, which is not what we agreed, and your tenant definition file says `inventory` on for both. Please:
1. **Apply D11.** `alpha-bakery`: `partial_payment`, `inventory` and `store_credit` all on. `beta-bakery`: all three off. Tell us when it is done (`config_version` moves).
2. **Enable a gateway with a sandbox token on one tenant** (for example `payments.gateways: ["helcim"]` on alpha, with a sandbox token at `/nahoana-test-tenants/alpha/helcim`), so we can test an online refund and confirm that the stored token is allowed to refund (decision D10).
3. **A tenant in a different time zone.** alpha is America/Moncton and beta America/Halifax, which share an offset. Please point us to an e2e tenant in another zone (or set one), so date handling can be tested.
4. **Create the operator tenant `nahoana` on the test function** (it is in your definition file but not live) so we can test the support-entry flow.

**DB team answer (2026-12-22, updated after the owner's go).** **Done on `test-nahoana-tenant-db` (2026-12-22): items 1, 3 and 4. Item 2 waits** (it needs a sandbox token from the account holder, and the owner's go-ahead for the gateway setting). Results: (1) alpha has `partial_payment`, `inventory` and `store_credit` on; beta has all three off; the definition files say the same. (3) `e2e-brewery` is now `America/Vancouver` (the other e2e tenants stay `America/Moncton`; the e2e generator carries it). (4) tenant `nahoana` (slug `nahoana`) is live with one SUPER_ADMIN, `nahoana-ops`; the set-password link is in the operator's key folder, and sign-in needs an emailed code, so the address must be able to receive staff mail (an SES sandbox account only delivers to verified addresses). Each settings write moved the tenant's `config_version`; refetch. What we found and proposed:

1. **D11 flags.** Your reading is right and so is the definition file's: `deploy/tenants/tenants.json` gives **alpha and beta the same features** (partial payment, inventory and the rest on, `store_credit` off), so it does not say D11 either. Two things to do: (a) set live `alpha-bakery` to `partial_payment`, `inventory`, `store_credit` all on, and `beta-bakery` all three off, with `scripts/tenant_settings.py` (each write moves `config_version`); (b) change the definition file the same way so a re-provision does not undo it. `store_credit` also needs its table to exist: `setup-db` already created it on the test function. We will confirm with the new `config_version` of each.
2. **Gateway and sandbox token.** The DB only stores `payments.gateways` (and `square_environment`, `square_location_id`); **it never reads the gateway token and cannot tell whether a token may refund** (no DB code touches Parameter Store; that is the console's job, question 4, decision D10). So: we set `payments.gateways: ["helcim"]` on alpha when you say so, and the sandbox token must be created by whoever holds the account (`/nahoana-test-tenants/alpha/helcim`, a SecureString, encrypted as agreed in question 4). Whether that token may refund is checked on your side, against Helcim's sandbox. We do not need the token value and do not want it in any file or message.
3. **Time zone.** All five live tenants besides beta are `America/Moncton`, including the three e2e tenants (their generator hard-codes it). Proposal: set **`e2e-brewery` to `America/Vancouver`** (a different offset, and a different date for evening orders). If you want a half-hour offset too, `America/St_Johns` on `e2e-clothing`. Both are tenant-settings writes (`locale.timezone`); the e2e generator will carry the new values so a re-provision keeps them. Say which you prefer. Note the e2e scenarios compare dates in the tenant's zone, so we will run them after the change.
4. **Operator tenant `nahoana`.** Defined in the file (sender `ya.nahoana+nahoana@gmail.com`, verified in SES), not yet created on the test function. We create it with `scripts/provision_tenant.py` (the sender rule now refuses without a verified sender; it is verified), then create one SUPER_ADMIN user with the set-password email, so you can try `POST /api/platform/tenants/<id>/enter`. The operator tenant uses the same flags as alpha today; tell us if it should differ.

### R6 (invoice and balance-reminder email routes): answer 2026-12-22

**Built and deployed to `test-nahoana-tenant-db` on 2026-12-22, contract `V2-0.0.10`** (prod not deployed; not yet tried with a real send on test: use a recipient SES accepts). Details, differences from the proposal and the link formats are in `docs/INVOICE_EMAIL_ROUTES_REQUEST.md`, section "Implementation". Two actions for you: the storefront must accept `/pay-balance/<invoice_id>?amount=&exp=&plt=` **without** a console `sig`, and the confirmation modal should say that sending retires earlier payment links.

## Requests: new endpoints and fields

These are gaps we found while mapping the console to V2. Please say which already exist, which you will build, and when. Ordered by how much they block.

| # | Request | Why | Blocks |
|---|---|---|---|
| R1 | **`market_id` on orders.** Accept it on `POST /orders/create` and `PUT /orders/update/<id>`, return it on every order read, and add a `market_id` filter on `GET /orders/list`. We send it today and V2 rejects unknown body fields, and `market_id` is not returned, so the board, prep sheet and calendar guess the market from the `delivery_method` text. | pickup market is a core grouping | Phase 4 (create and edit), board, prep sheet, calendar, reports by market |
| R2 | **Report numbers the stats routes do not give.** The `stats` routes take only a `period`; the console needs a `from` and `to` window and these breakdowns, per period and tenant: **fees by `payment_source`** (sum of `charge_amount`), **tax paid**, **payments by `payment_type`**, **delivery order count**, **outstanding balances** (`balance_due` of Pending, Sent and Overdue invoices, with age buckets), and **committed revenue** (orders in Payment Received and In Preparation, at their real totals, not an estimate). If a route can return these, say which. | the console scans every invoice and payment in the range today; this does not scale with tenants | Phase 9 (bounded reports) |
| R3 | **Invoice search by customer.** `GET /invoices/list?q=` searches `invoice_number` only, and `/invoices/search` is gone. Please let `q` also match `client_name` and `order_number`, or add a `client_name` filter. | staff search invoices by customer name | Phase 4 |
| R4 | **Customization groups on item reads.** The items list returns `options[]`, but customization groups need one call per item. A declared `?include=customization_groups` (or a bulk read) would stop the console fanning out per item on order create and edit. `include_options` is rejected today. | catalogue load for the order form | Phase 4 (performance only) |
| R6 | **Invoice and balance-reminder email routes** (owner decision D7). Full write scope in `docs/INVOICE_EMAIL_ROUTES_REQUEST.md`: `POST /api/invoices/<id>/send` and `POST /api/invoices/<id>/send-balance-reminder`, MANAGER+, tenant sender rule, audit events, daily cap. | staff-sent mail follows the tenant's sender, switches and limits; removes mail code from the console | Phase 8 |
| R5 | **Audit read for a tenant ADMIN (optional).** Audit events are SUPER_ADMIN only, and tenants have no SUPER_ADMIN. A tenant-scoped read of user-management events at ADMIN would let a tenant see who changed what. | tenants cannot review their own account changes | Phase 5 (nice to have) |

### DB team answers to R1 to R6

R1 to R5 are deployed to `test-nahoana-tenant-db` (2026-12-21, commit `acd0545`), contract `V2-0.0.8`. R6 (answered under question 10, "R6 (invoice and balance-reminder email routes)") is built and deployed 2026-12-22, contract `V2-0.0.10`. Prod is not deployed.

| # | Exists today? | Answer |
|---|---|---|
| R1 | **No.** The order record had no `market_id`. | **Built.** `market_id` (optional, validated against the tenant's markets, `404` if unknown) on `POST /orders/create` and the delivery-details update (`null` clears it); returned on every order read; `GET /orders/list?market_id=` filters. Existing orders read as `null`. |
| R2 | **No.** The `stats` routes took only `period`. | **Built:** `GET /api/stats/period-report?from=&to=` (MANAGER and above, at most 366 days). Window numbers: `payments.fees_by_payment_source[]`, `payments.tax_paid`, `payments.by_payment_type[]`, `delivery_orders`. Snapshots as of now, not limited by the window: `outstanding` (Pending, Sent and Overdue invoices with a balance, age buckets `0-30`, `31-60`, `61-90`, `90+`) and `committed_revenue` (Payment Received and In Preparation orders, at the invoice total or the order's lines). Cached per tenant like the other reports. |
| R3 | **Partly.** `q` already matched the invoice number and the client name (the contract text said the number only). | **Built:** `q` also matches the order number and the order id. Contract text fixed. |
| R4 | **Yes, by the code.** | **Checked live (2026-12-21).** Alpha and beta now have a pick-your-own box item each; `GET /api/items/list` returns `customization_groups[]` on the item, with the option-level group carrying `option_ids`. Data below. |
| R5 | **No.** | **Built:** `GET /api/audit/user-events?from=&to=` (a signed-in ADMIN or SUPER_ADMIN session, not a key). Only account and sign-in events (`login_success`, `login_failure`, `account_locked`, `account_unlocked`, `logout`, `session_revoked`, `password_reset`, `password_changed`, `user_*`); another `event_type` is `400`. The full log and export stay SUPER_ADMIN. |

**R4 test data on `test-nahoana-tenant-db` (written with the tenants' admin keys; `customization` is already on for both).**

| | alpha | beta |
|---|---|---|
| Category | Macarons (existing) | Pastry Boxes (new) |
| Item | `Macaron Box` (`ALPHA-MAC-BOX`), id `items_38c92ab0f9fa` | `Pastry Box` (`BETA-PASTRY-BOX`), id `items_0e4e81bba8e1` |
| Options | Box of 6 (capacity 6, 18.00), Box of 12 (capacity 12, 34.00) | same |
| **Item-level** group (offered with either box) | `Flavour Selection`: slot fill, required; Madagascar Vanilla, Salted Caramel, Raspberry, Pistachio (+0.50) | `Flavour Selection`: Butter Croissant, Pain au Chocolat, Almond Croissant (+0.75), Cinnamon Swirl |
| **Option-level** group (Box of 12 only) | `Ribbon Colour`: optional, one of Ivory, Gold (+1.50), Blush Pink (+1.00) | `Box Finish`: optional, one of Plain Kraft, Printed Gift Box (+2.00), Window Box (+1.00) |

The groups are in each tenant's own library (`GET /api/customization-groups/list`); the shared-library flag `shared_customization_groups` is still off for both and was not needed.

## Branding request (your revised `ADMIN_CONSOLE_BRANDING_CUSTOMIZATION_REQUEST.md`)

Thank you for the revision. Operator-set branding delivered on `tenants/current`, with `branding_customized` and `public_mode`, works for us. The console renders it and applies its own contrast guard.

- [x] **Release.** *Answered: yes, deployed on `test-nahoana-tenant-db` on 2026-12-21 (code `a09d4b1`, table `nh_test_TenantBranding` created by `setup-db`). `alpha-bakery` is `full` with all 17 fields; `beta-bakery` is `generic` with 15 fields; both read `branding_customized: true`; the e2e tenants and any new tenant have none (defaults).* The branding record, `tenants/current` and `tenants/public` changes and `scripts/tenant_branding.py` are in V2-0.0.7. Please confirm they are **deployed on `test-nahoana-tenant-db`**, and which test tenant has branding set (and which is `generic` versus `full`).
- [ ] **Fonts.** The contract allows `system` and `inter` only. We will send the extra families for the `font` enum when Phase 6 chooses them.
  - **What needs doing (2026-12-22).** Today the DB accepts only `system` and `inter` for `branding.font` (the constant `BrandingFont` in `src/models/constants.py`). The console team picks the extra families in their Phase 6 (their open item O6) and writes the CSS for each; the DB stores only the name, never a font name or URL. When the list arrives the DB adds the values to `BrandingFont`, regenerates the contract and the `tenants` Postman collection, and deploys to test. Until then a tenant that sets any other font gets a validation error. **Owner action:** ask the console team for the list, or choose it and send it to us.
- [ ] **Our replies to your proposals (Q2 to Q6, O1, O2, O5 to O8).** Owner to confirm before sending; draft answers are in the Phase 7 doc. Items we own: the font list (we will send the enum values) and deleting any branding images we store.
  - **What needs doing (2026-12-22).** The DB's proposals in `ADMIN_CONSOLE_BRANDING_CUSTOMIZATION_REQUEST.md` (Q2 to Q7) were never confirmed by the owner; the console's draft answers are in its `PHASE_07_TENANT_CUSTOMIZATION.md`. **Owner action:** read the drafts and confirm or change each one: Q2 the console stores the images in its own bucket; Q3 no contrast check on the server; Q4 the audit log is the only history; Q5 operators see the branding block on `GET /api/platform/tenants/<id>`; Q6 `store.name` stays operator-only; Q7 timing. None of them blocks a build: they only decide what the DB treats as settled, and the write route, the image host allow-list and tenant self-service stay deferred either way. Then the DB records the decisions in the request document and ticks this box.
