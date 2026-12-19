# 03. Candidates: every potential move

One section per candidate. **C** = candidate to move or to build outside; **N** = considered and **not** moving. Each says what moves, what stays, what it touches, the risks, an effort guess (S: days, M: 1 to 3 weeks, L: more; these are guesses, not estimates from a plan) and a verdict.

Verdicts: **Do** (clear gain, low risk), **Do later** (gain, but depends on another step or on measurement), **Cache first** (fix inside the core before considering a move), **Build outside** (new capability, never put it in the core), **Do not move**.

| ID | Candidate | Verdict | Priority |
|---|---|---|---|
| C1 | Notification worker | Do | 1 |
| C2 | Scheduler | Do | 2 |
| C3 | Reporting service | Do later (measure first) | 3 |
| C4 | Platform operations Lambda | Do later | 4 |
| C5 | Webhook receiver | Build outside | 5 |
| C6 | Geocoding | Cache first | none |
| C7 | Storefront events (consent, attribution) | Build outside | with demand |
| C8 | Carriers and push | Build outside | with demand |
| C9 | Usage metering | Already decided: own repo | none here |
| C10 | Media (images) | Do not decide yet | none |
| N1 to N7 | Catalogue, order and money path, inventory ledger, staff auth, audit writes, limiter/metrics/cache, tenant registry | Do not move | |

---

## C1. Notification worker

**What moves:** sending email (SES), per-tenant daily caps on emails, retry, delivery status, and later push notifications. A queue (SQS) between the core and a worker Lambda.

**What stays in the core:** deciding that an email is due (order created, payment recorded, order updated, inquiry received, stock crossed a threshold) and the data it needs. Staff OTP and password emails stay inline in the first step.

**Today (code):** `EmailService.send_email()` is a blocking SES call awaited inside the request, 11 call sites (see 01 D1). `resolve_sender()` picks the tenant's verified sender or the platform's shared sender and the tenant's contact as reply-to. Caps are counted in `AuthAttempts` per send. Templates are in `src/email_template/` (order confirmation, order update, payment received, customer receipt, inquiry x2, low-stock inline, OTP, password reset, password changed, set-password link).

### Design

1. **Core renders, worker sends (step 1a).** The core builds the finished message (to, subject, text, html, tenant, a dedupe key, a kind) exactly as it does now and puts it on the queue instead of calling SES. The worker holds only SES, the cap check and status recording. Reason: the templates need order, client and settings objects and the order link; keeping them in the core avoids copying the models into a second repo on day one. The worker is then about 150 lines.
2. **Templates move later (step 1b), only if wanted.** Moving rendering needs the worker to read order, client and settings data and to hold `ORDER_LINK_TOKEN_SECRET` (the order-update email mints a derived link token). Not recommended until a second reason exists, such as per-tenant template editing.
3. **Message shape** (JSON, tenant-stamped): `{message_id, kind, tenant_id, to, subject, text, html, sender_hint, reply_to, cap: "customer|internal|staff|none", link_ref?, created_at}`. The worker re-checks the tenant exists and is not offboarded before sending; it never trusts a `tenant_id` more than the core's own queue role.
4. **Status and idempotency.** SQS standard queues deliver at least once, so a message can arrive twice. Keep a small `EmailOutbox` table (key `tenant_id` + `message_id`, conditional put on first send, status `queued` / `sent` / `failed` / `capped`, `sent_at`, error). This also gives, for the first time, a record of what was sent for every email type (today only `Inquiry` has one). Per-tenant visibility in the console is then possible.
5. **Failures.** Retry with backoff through the queue; after N attempts to a dead-letter queue with an alarm on depth. The existing `EmailsSent`, `EmailsFailed`, `EmailsCapped` metrics keep their names and dimensions (Phase 8 depends on them, see C9); the worker emits them.
6. **Caps.** `limits.emails_per_day` moves from "checked before sending in the request" to "checked by the worker". A capped email is recorded `capped` and the metric emitted; the request that caused it can no longer know. Today it does not surface to the caller either (best-effort), so no behaviour the caller can see is lost.
7. **Inline mode stays.** A setting (for example `NOTIFY_MODE=inline|queue`, per environment) keeps today's behaviour for local development (there is only DynamoDB local in `docker-compose.yaml`), for the 47-file test suite, and as an instant rollback. This is also the seam: introduce a `notifier.send(message)` function in the core first (step 0 of the roadmap), with inline as its only implementation, so the later switch touches one place.

### Security point that needs a decision

The order confirmation's "View my order" link contains the **plaintext `access_token`**, which `CLAUDE.md` says is never persisted: it exists only in memory for the creation request. A queued message carrying the rendered email body **persists it** in SQS (and in the dead-letter queue) until it is consumed or expires. Options:

| Option | Cost |
|---|---|
| Queue with server-side encryption (KMS), retention of hours (not the 4-day default), the same on the dead-letter queue, and never log message bodies | Small; the token is a 192-bit capability that already travels by email, so the added exposure is bounded to the queue's retention and IAM. **Recommended**, but it needs the owner's explicit acceptance because it changes the "never persisted" rule. |
| Send the confirmation inline (as today) and queue everything else | No new exposure; keeps the largest SES wait on the order-create path. |
| Replace the plaintext token in that email with a derived `read`-scope link token minted by the worker | Spreads `ORDER_LINK_TOKEN_SECRET` to a second function, and changes what the customer's link can do (the real token is not the same credential). |

### Impact on the contract

None for any request or response, except `POST /api/notifications/order-confirmation`, which today answers `{success, email}` after sending and would answer "queued". Check the callers (`nahoana-tenant-admin`, storefronts) before changing that answer; keep a `?wait=true` or an inline path for that one route if a caller depends on it.

### Risks

- A message lost between "order committed" and "message enqueued" (the same window exists today between commit and send). A transactional outbox (write the `EmailOutbox` row in the same `TransactWriteItems` as the order, a stream or poller forwards it) closes it, but is a larger change. Start without it; the failure mode is no worse than today.
- Ordering is not guaranteed; no email depends on another today.
- The queue is another thing to deploy by hand (CI/CD is postponed).

**Effort:** M (queue, worker, outbox table, `notifier` seam in the core, IAM role, alarms). **Verdict: Do.** Largest effect on checkout latency for the least change.

### OTP, reset and sign-in emails (sub-decision)

Keep inline in step 1. Reasons: the sign-in flow wants immediate delivery and an immediate error if the sender is unavailable; staff caps are separate (`staff_emails_per_day`) and designed so the customer cap cannot lock staff out. Revisit with a second, high-priority queue if SES latency shows up in login timings.

---

## C2. Scheduler

**What moves:** the *trigger* for anything time-based, and a small amount of job logic. Not the business rules.

**Today:** nothing runs on a schedule. The routes that jobs need already exist for some cases (`POST /api/orders/release-stale-drafts`), and the data exists for others (`payment_schedule`: `due_date`, `overdue`, `overdue_amount`).

### Jobs

| Job | Source | Needs | Where the logic lives |
|---|---|---|---|
| Release stale Draft orders | `docs/INVENTORY_STOCK_COUNT_REQUEST.md`; `TODO.md` `[missing]` | per tenant, daily; calls existing route/logic | core (`order_service.release_stale_drafts`) |
| Payment reminders and overdue | `FUTURE_RELEASES.md` "Payment reminders" | find unpaid instalments due soon or overdue, mint a pay link, enqueue an email, record "reminded" so nothing is emailed twice, per-tenant opt-out, language, timing settings | scheduler for finding and the ledger; **link minting stays in the core** (`GET /api/pay-link/<id>/token`) |
| Low-stock digest | `inventory.low_stock_alerts`, today per-crossing email | optional daily digest instead of one email per crossing | scheduler reads, worker sends |
| Prep reminders / digest | `TODO.md` idea | actionable statuses, date window, grouped by pickup and delivery, per tenant schedule | reporting service data, worker send |
| Sales summary emails (hourly, daily, monthly) | `TODO.md` idea | per tenant schedule and recipients, time zone, "as of now" window | reporting service data, worker send |
| Tenant lifecycle checks | `HOWTO_TENANT_ONBOARDING_OFFBOARDING.md`; 90-day key-rotation flag | retention expiry, key age | platform operations (C4) |

### Design

- EventBridge Scheduler rules (one per cadence) invoke one small Lambda. That Lambda lists active tenants from the registry, and for each due job enqueues one per-tenant message. A second consumer (or the same Lambda by message type) runs the job for that tenant. Per-tenant messages give per-tenant failure isolation and let one slow tenant not block the rest (this is the fan-out the sales-report idea in `TODO.md` already describes).
- A job is **idempotent per (tenant, job, window)**: a conditional write of a `JobRun` row (`tenant_id`, `job#window`, status) before running, so a duplicate trigger does nothing.
- **How a job acts on tenant data** is the main open design question (see 04, "How satellites act on tenant data"): call the core's routes with a service credential (invariants stay in the core, one extra hop), or import the business logic in-process under `tenant_scope(tenant)` (fewer hops, but a second copy of the models and write access to the tables). Recommended: HTTP with a service credential for anything that changes order, invoice, payment or stock state; direct reads for anything that only reads.
- Time zones: every tenant has `locale.timezone` and dates are local wall clock, so "daily at 02:00" is evaluated per tenant by the scheduler, not by EventBridge.

### Risks

- A new credential kind in the V2 contract (service key) and a new actor in the audit log (`system:scheduler`).
- Reminders are customer-facing and money-adjacent: an error emails real customers. Needs a dry-run mode and a per-tenant switch off by default.

**Effort:** S for stale-draft release alone (EventBridge rule plus an authorised call); M for reminders with the ledger. **Verdict: Do.** Unblocks features that cannot exist today and removes the "no trigger" gap from `TODO.md`.

---

## C3. Reporting service

**What moves:** the 14 `/api/stats/*` routes (list in 02, 2.1); the report requests not yet built (cohort, LTV, conversion funnel, profit/loss, sales summary data); optionally audit export (N5).

**What stays:** the data. The reporting service reads the same shared tables with a **read-only** IAM role; it owns its own derived tables (rollups) and nothing else writes them.

### Design

1. **Phase R1: bounded reads.** Add a date-bucket index (`tenant_id` + `created_at`, with `DateBucketIndex` as the name used in `sw-db-lambda`'s request) to Orders, Invoices and Payments so a window reads only the window. The mechanism and caveats are in `FUTURE_RELEASES.md`, "Adding a GSI after several customers are onboarded" and `scripts/add_gsi.py` (create the index first, deploy the code that uses it second; keep `tenant_id` in the partition key so tenants stay isolated; test on the `nh_test_*` tables). Note this is also worth doing **inside the core** if C3 is delayed: it fixes D2 for the dashboard without any new function.
2. **Phase R2: separate function.** Same code, own Lambda, own reserved concurrency and memory, read-only role. Reports can no longer starve checkout, and a report bug cannot take the core down. The core serves the old paths as a **proxy or redirect** during the transition (see 04, "Strangler path") and announces `Deprecation` / `Sunset` using the contract's mechanism.
3. **Phase R3: rollups.** For the whole-history reports (LTV, cohort, repeat customers), maintain per-tenant, per-day aggregates in the reporting service's own table, fed by DynamoDB Streams on Orders, Invoices and Payments (or a nightly job from C2). Report calls then read aggregates, not records. Stream consumers must be idempotent and handle refunds (negative payment rows) and cancellations.
4. **Phase R4: report data for emails.** The sales-summary and prep-digest jobs ask the reporting service for their numbers, the worker (C1) sends.

### Which pending requests it absorbs

| Request (in `sw-db-lambda/docs/`) | Lands in | Needs from the core |
|---|---|---|
| `REPORTING_BACKEND_REQUEST` | R1 to R3 as above | date-bucket attribute on write |
| `COHORT_REPORT_BACKEND_REQUEST` | R3 | none |
| `CUSTOMER_LTV_BACKEND_REQUEST` | R3 | none |
| `CONVERSION_FUNNEL_BACKEND_REQUEST` | needs a new `attribution_source` field on Order, written by the storefront; report in C3, capture in C7 | one new optional order field (MINOR) |
| `PROFIT_LOSS_BACKEND_REQUEST` | report in C3 | `cost_price` on the item option (MINOR; catalogue stays in the core) |

### Risks

- **Authorization is duplicated.** `/api/stats` routes require MANAGER or above and hide money fields from `VIEWER`. The reporting service must apply the same credential and role rules, which means it must verify keys, staff sessions and tenant status itself, or sit behind the core's gateway. See 04, "Credentials in a satellite". Do not weaken this: reports contain revenue.
- Two places must understand the data model (the core writes it, the reporting service reads it). A model change in the core can break a report silently. Mitigate with a shared model package and a contract test.
- Reading directly from the tables creates a coupling to the table schema that the HTTP API does not have. Accept it for reads; never for writes.
- Not measured: the real size of any tenant. If the largest tenant has a few thousand orders, R1 inside the core is enough and R2/R3 can wait.

**Effort:** R1 S to M; R2 M (mostly auth and deployment); R3 L. **Verdict: Do later.** Do R1 first and measure; split into its own function when a report call is seen to hurt checkout, or when the first R3 report is requested, whichever comes first.

---

## C4. Platform operations Lambda

**What moves:** the 10 `/api/platform/tenants/*` routes, `POST /api/platform/setup-db`, `GET /api/platform/audit/events`; the scripts that already do the same work (`provision_tenant.py`, `provision_all.py`, `tenant_keys.py`, `tenant_settings.py`, `tenant_users.py`, `add_gsi.py`, `backfill_*.py`, `seed_from_csv.py`, `sync_lambda_env.py`); and the items `FUTURE_RELEASES.md` already assigns to "a different Lambda (platform operations)": point-in-time recovery on table creation, single-tenant restore, key rotation, offboarding bucket access and expiry, a migration runner.

**Why:** these are operator-only, rare, long-running, memory-heavy or dangerous (delete), and need a different, stronger credential (platform key + operator session + typed operator name) than any customer-facing call. They have no business sharing a process or an IAM role with checkout. The role that can **delete a tenant's partitions and write to the offboarding bucket** should not be the same role customers' requests run under. This is the strongest *security* reason in this document.

**Design points**

- Export and delete become **jobs**, not request handlers: the route starts an export (a job row, then the work runs from a queue or Step Functions task), and the operator polls a status route. This removes the memory limit and the HTTP timeout. Today's `export_tenant` reads tables one at a time into memory; a streaming writer to S3 multipart upload removes the in-memory cap the module docstring warns about.
- The safety rules stay exactly as built: export manifest written last, deletion re-checks the manifest and the retention period and the tenant status, only the tenant's own partition is touched.
- `enter` (operator session scoped to a tenant) and `suspend`/`reactivate`/key issue and revoke write to tables the core **reads on every request** (tenants, tenant API keys, staff sessions). The core's 60-second registry cache still applies, as the Phase 7 notes say.
- Setup and index changes: `setup-db` creates missing tables only; adding a GSI to a live table is a script today. A platform Lambda with its own role can own both, and report missing indexes (the open item in `FUTURE_RELEASES.md`, point 7).

**Risks:** a second place that must understand tenant records and the registry; operator sessions and tokens must remain valid for both functions (shared secret or shared verification code); the `enter` flow has to be checked end to end. Moving routes changes the base URL the operator tooling uses, and `HOWTO_PLATFORM_OPERATORS.md`, `postman/` and `scripts/e2e` reference them.

**Effort:** M for the routes with the same code; L if export becomes an asynchronous, streamed job. **Verdict: Do later**, as soon as the first real tenant's data is large enough that an export would not fit comfortably, or before the first external tenant offboards, whichever comes first. The IAM separation argument alone justifies it before the first external tenant.

---

## C5. Webhook receiver

**What it is:** a new function, not a move. Square and Helcim notify of transaction results; today the storefront charges at the gateway and then calls this API to record the payment. If that second step fails (browser closes, 524, Lambda error), a customer is charged and no payment exists. `TODO.md` lists "Inbound Webhook Lambda (Square / Helcim)".

**Design**

- Public endpoint, no API key, **signature-verified** (each provider's HMAC), tenant resolved from the provider account or a path token mapped in the registry (a body or query `tenant_id` is never trusted).
- It does not write payments. It enqueues "gateway says transaction X for amount Y succeeded" and a consumer calls the core's `POST /api/payments/create` (service credential) or reconciles against it. The core's atomic claim (`PaymentClaims`, key `txn#<number>`) already makes a duplicate record harmless, so the storefront path and the webhook path can both fire and only one payment is stored.
- A payment the webhook finds with no matching order or with a different amount goes to `needs_review`, the state the pay-link intent flow already uses.

**Why outside:** a public, internet-facing endpoint with provider-controlled input should not share a process with the staff and storefront APIs; a bug or a flood there must not reach checkout. It also needs the provider secrets, which the core never needs.

**Open:** which gateway features and which tenants; whether `PAYMENT_IDEMPOTENCY_BACKEND_REQUEST.md` asks for anything beyond the atomic claim (`FUTURE_RELEASES.md` flags it for checking and this analysis did not resolve it).

**Effort:** M. **Verdict: Build outside**, when a tenant takes online card payments in production and the first "charged but not recorded" case is seen or feared.

---

## C6. Geocoding

**Today:** Nominatim, shared by every tenant at 1 request per second, called inside order pricing, address edits, market save and `POST /api/delivery/estimate` (see 01 D5). No cache.

**Options**

| Option | Notes |
|---|---|
| **Cache in the core (recommended first)** | A `GeocodeCache` table keyed by a normalised address, with the result and a source; read before calling Nominatim, written after. Removes repeat lookups, lets the platform-wide 1 rps limit hold, makes the daily per-tenant cap count only real calls. No new function, no new hop, and orders keep pricing in one process. |
| Separate geocoding Lambda | Adds a network hop to order create and update for a result that has to be known to price the order. Gains little over the cache; do only if a paid geocoder with its own key and rate management is adopted, then it is a clean boundary. |
| Queue it | Not possible for order pricing: the delivery line needs the distance now. Possible for market create and update (done once, not in a customer's path). |

**Verdict: Cache first.** Reconsider a separate service only if the provider changes. `GEOCODING_USER_AGENT` is one platform value today; a paid provider would add a per-platform secret that belongs in one place.

---

## C7. Storefront events (consent records, attribution)

**What:** `POST /api/consents` (a visitor's consent choice, with proof for privacy law: `CONSENT_RECORD_BACKEND_REQUEST.md`) and the `attribution_source` capture for the conversion funnel (`CONVERSION_FUNNEL_BACKEND_REQUEST.md`). Both are high-volume, append-only, written by the storefront's server, never read on the checkout path, and tolerant of loss (the storefront does not wait on them).

**Verdict: Build outside.** Do not add them to the core. A small ingestion function with its own table (or Kinesis Firehose to S3) keeps visitor-level volume away from the commerce tables. The one field the core needs is an optional `attribution_source` on the order (MINOR contract change); the consent store is entirely separate. Reports on them belong to C3.

---

## C8. Carriers and push notifications

**What:** FedEx, Canada Post, UPS, DHL and Dragonfly labels and tracking; device-token registration and push (FCM, APNs). Both are in `TODO.md` as ideas.

**Verdict: Build outside**, behind the queue from C1 for sending and a `ShippingService` interface for carriers. Reason: each is an outside integration with its own credentials, rate limits, webhooks and failure modes. The core should hold only what it holds for orders today (tracking number, delivery status transitions) and receive updates through its own routes. Push uses the same worker as email.

---

## C9. Usage metering and billing data

Already decided: its own repository and Lambda with its own analysis (`docs/multi-tenancy/PHASE_08_USAGE_METERING.md`, answer 8.2). This repo keeps a contract: metric names and dimensions (`Requests`, `Errors`, `RateLimited`, `OrdersCreated`, `PaymentsCreated`, `EmailsSent`, `EmailsFailed`, `EmailsCapped`, namespace `Nahoana/TenantDb`, dimension `TenantId`), `tenant_id` and `created_at` on every record, a read-only role for the metering Lambda.

**Effect on this plan:** C1 moves the email metrics' source from the core to the worker. The names and dimensions must not change, and the worker must emit them with the same `TenantId`. List this as an obligation of C1.

---

## C10. Media (item images)

**Observed:** the contract has image routes on items (`create-item-image`, `update-item-image`, deactivate), and the workspace has a `cvt-img-png-webp` folder. How images are stored and served was **not verified** in this analysis (the CLAUDE.md of `sw-db-lambda` says the S3 service was removed as unused).

**Verdict: Do not decide yet.** If uploads or image processing (resize, WebP) are ever handled by the API, they should go to a presigned-upload path to S3 and an image-processing function from the start, not through the core. Confirm today's behaviour before deciding.

---

# Not moving

Each of these was considered and rejected, so the question is not re-opened without new evidence.

## N1. Catalogue (items, categories, customization groups, discounts, markets)

The 49 + 16 + 7 + 14 + 6 routes are the largest group by count, which makes them look like the obvious thing to cut. They are not: items, customization groups and discounts are **inputs to order pricing and validation inside the order transaction** (the order builder reads the item master for price and taxability, validates customizations against the group, resolves a discount). Putting the catalogue in another service turns every order line into a remote call or a stale cache, and "real catalogue prices are always server-derived" is a security property worth keeping in one process. The way to shrink this group is the **alias retirement** in 02 section 3 (19 + 4 + 4 + 1 + 1 verbs), not a move. A read-only public catalogue for storefronts (cacheable at a CDN) is a separate idea and would be a read replica, not a move; not analysed here.

## N2. Staff authentication and sessions

23 routes. `check_api_key` and session validation run on **every request**; the session is re-checked in full each call so a role change or revoke is immediate. An external identity service means a network call on every request or a token that cannot be revoked at once, which the contract promises it can. A managed identity provider (Cognito) would be a different project with a migration of password hashes, MFA and the audit trail. Do not do it as part of reducing scope. What does move: the emails (C1).

## N3. Orders, preorders, invoices, payments, pay links, refunds

The money path. One payment write is a `TransactWriteItems` of the claim and the payment; the status cascade touches payment, invoice and order; `compute_payment_outcome`, partial payment schedule, store credit, refund rules and the status table live together. The order total used for the payment check comes from the same pricing code as order create. Splitting any of this introduces distributed transactions or reconciliation where today there is one atomic write. The order's lifecycle table, access tokens (`X-Order-Token`, link tokens, pay-link tokens) and the guessable-ID protections all depend on being enforced in one place. Everything around it moves (emails, jobs, reports, webhooks); it does not.

## N4. Inventory ledger and stock counts

The ledger is written inside the same transaction as order create, cancel and edit, and `block_on_insufficient_stock` is decided atomically "so two simultaneous orders cannot both take the last unit". Moving it breaks that guarantee. Only the *alert* (C1) and the *stale-draft trigger* (C2) leave.

## N5. Audit log

**Writes stay.** `audit.op(event)` is added to the same `TransactWriteItems` as the action it records, so an action and its record cannot disagree. A remote audit service would break that.

**Reads may move** (optional, with C3): `GET /api/audit/events` and `.../export`. They are read-only, tenant-scoped, MANAGER-or-above. Move them only if export volume becomes a problem; until then they cost nothing.

## N6. Rate limiter, metrics, record cache

All deliberately in-process and cheap (01, section 3). An external limiter would add a hop to every request and, because the current one fails open on purpose, would add a new way to fail closed.

## N7. Tenant registry, settings, feature flags (`/tenants/current`, `/tenants/public/<slug>`)

Read on every request (cached 60 s per container); `tenant_settings.py` (1,259 lines) validates every setting. It stays the core's, and satellites read the same table. The only writer from outside is C4 (suspend, keys), which already works through the table.

---

## Cross-candidate dependencies

```
C1 (queue + worker) <-- C2 (jobs enqueue emails)
                    <-- C3 R4 (report data for emails)
                    <-- C5 (webhook failures notify staff)
                    <-- C8 (push)
C2 (scheduler)      <-- needs the service credential (04)
C3 R1 (date index)  <-- the "adding a GSI" plan in FUTURE_RELEASES.md
C3 R2/R3            <-- credentials in a satellite (04)
C4                  <-- operator session shared with the core (04)
C5                  <-- service credential, payment claim (already built)
```

Build order follows the arrows: C1, then the service credential and C2, then C3 R1, then the rest.
