# 01. Current state and drivers

Facts below were read from the code and docs on 2026-12-18. File paths are in this repo. Where something was inferred and not verified, it says so.

## 1. What the deployment is today

- One Quart app behind Mangum, one Lambda function per environment, shared by **all tenants**, all key kinds (admin, ecom, console, platform) and every kind of work (checkout, back-office, reports, platform operations).
- One set of shared DynamoDB tables keyed by `tenant_id`. Reserved concurrency is **one pool for everyone**. `docs/FUTURE_RELEASES.md` records a live check where a quiet tenant lost requests to the Lambda throttle while another tenant was flooded, and notes the per-tenant limiter does not cover this.
- Code size (Python under `src/`): about 25,000 lines. Largest: `tenant_settings.py` 1,259, `order_logic.py` 1,006, `base_handler.py` 909, `base_dao.py` 841, `dynamodb_service.py` 806.
- V2 contract: 237 documented route entries, 186 distinct paths (51 duplicate verbs). Largest groups: Items 49, Orders 35, Staff users 23, Categories 16, Invoices 14, Discounts 14, Analytics 14.

## 2. Drivers: what makes the core a bottleneck

Each driver says where it is, why it matters, and the evidence.

### D1. Email is sent inside the request

- `EmailService.send_email()` (`src/services/email_service.py`) is a **synchronous boto3 SES call**. It is called from async handlers with no `asyncio.to_thread`, no task and no queue (the only `to_thread` in `src/` is the geocoder). A search for `create_task` / `ensure_future` finds only a comment in `tenant_context.py`.
- The code and docs call these sends "fire-and-forget". They are **best-effort but awaited**: a failure is caught and logged, but the request still waits for SES, and the event loop is blocked while it does.
- 11 `EmailService()` call sites: order confirmation, order update, payment received (internal), payment receipt (customer), inquiry (internal and customer), low-stock alert, staff OTP, password reset, password changed, set-password link.
- Failures are not retried and not recorded anywhere except a log line and the `EmailsFailed` metric. `Inquiry` rows do record `internal_email_status` / `customer_email_status`; nothing else does.
- Per-tenant daily caps (`limits.emails_per_day`, `staff_emails_per_day`) are counted in the `AuthAttempts` table on every send, so each email also costs a DynamoDB write inside the request.
- Impact: p99 of order create and payment create includes SES latency; an SES slowdown slows checkout; a Lambda timeout during a send can lose the email and still commit the order.

### D2. Reports read a tenant's whole history on every call

- `src/business_logic/analytics_logic.py` calls `OrderDAO.scan()`, `InvoiceDAO.scan()`, `PaymentDAO.scan()`, `ItemDAO.scan()`, `ClientDAO.scan()` (the dashboard does four in one call), then filters and groups in Python.
- In this repo `scan()` is **not** a cross-tenant table scan: for a tenant table `scan_table()` (`src/services/dynamodb_service.py`) is a `Query` on the calling tenant's partition, following every page. So the DynamoDB cost and the data in memory grow with **that tenant's own history**, not with the platform's size, and one tenant's report never reads another tenant's rows. (The Sweet Vanilla request `REPORTING_BACKEND_REQUEST.md` describes a true table `Scan`; that was `sw-db-lambda`, and the multi-tenant key design changed it.)
- What is still a problem: the window asked for does not bound the read (a "this week" dashboard reads every order the tenant ever placed); all pages are held in the Lambda's memory at once; the aggregation is CPU work on the event loop; and the cost grows with the age of the tenant, so the heaviest users get the slowest reports and the biggest memory use.
- Mitigation that exists: a per-tenant, per-container result cache of `ANALYTICS_CACHE_TTL_SECONDS` (default 60) in `src/handlers/analytics.py`. It helps repeat calls on a warm container; it does nothing for the first call, for a cold container, or for a different window.
- `GET /api/items/low-stock` and `POST /api/orders/release-stale-drafts` use the same whole-partition read (`ItemDAO.scan()`, `OrderDAO.scan()`). `DeliveryDateIndex` is the one date-bounded index built so far (used by the orders list).
- The same pool: a large tenant's dashboard competes for memory and CPU with every other tenant's checkout on that container.
- `sw-db-lambda/docs/REPORTING_BACKEND_REQUEST.md` (date-range GSI, Query instead of Scan, rollups) was never ported. Its phase 1 (a date-bucket index) is still the right bounded-read tool for the reporting service; see [03 C3](03_CANDIDATES.md#c3-reporting-service).
- Four more report requests from Sweet Vanilla (cohort, LTV, conversion funnel, profit/loss) need whole-history reads per client. They cannot be answered by bounded list endpoints, so they will make D2 worse if added to the core.
- Not measured: how large the biggest real tenant is today. If every tenant is small, D2 is a future risk, not a present one. Measure first (05, step 0).

### D3. Tenant export and deletion run inside a request-shaped Lambda

- `src/business_logic/tenant_lifecycle.py`: `export_tenant()` reads every table's records for the tenant into memory, builds each JSONL body in memory and puts it to S3; `delete_tenant_data()` queries then batch-deletes every partition. The module docstring says it plainly: "fine for a tenant of this size, a streaming export is the change to make if one ever outgrows a Lambda's memory."
- It is reached by `POST /api/platform/tenants/<id>/export|offboard|delete`, i.e. an HTTP call with the API Gateway or Function URL timeout and the Lambda's memory and 15-minute limit.
- `FUTURE_RELEASES.md` already assigns point-in-time recovery, single-tenant restore and key rotation to "a different Lambda (platform operations)".
- Impact: a big offboarding can time out half-way (the design is safe: the manifest is written last and deletion re-checks it, so a failed export changes nothing), but it occupies a concurrency slot and memory the customers need.

### D4. No scheduled work exists

- `FUTURE_RELEASES.md`: "A Lambda in this repo only runs when a request arrives, and a reminder must go out when no request is happening." `TODO.md` lists the same gap for stale-draft release (`[missing] a scheduled trigger`).
- Waiting on a trigger today: stale-draft release (`order_service.release_stale_drafts`, route exists, nothing calls it), payment reminders (due dates and overdue are computed and exposed, nothing sends), sales summary emails, prep digests, and any usage metering.
- This is not a load problem. It is a capability the core cannot provide by itself, and the options that avoid a new function (EventBridge calling a route on the core) put the job's load back on the shared pool.

### D5. Geocoding in the pricing path, shared rate limit

- `src/services/address_calc.py`: Nominatim (OpenStreetMap), run with `asyncio.to_thread` and a 10 s timeout, called from order create and update, address edits, market create and update, and `POST /api/delivery/estimate`. Nominatim's policy is 1 request per second **for the whole platform**.
- The per-tenant daily cap (`limits.geocodes_per_day`) protects against one tenant using it all. `CLAUDE.md` in `sw-db-lambda` names "no caching layer" as the next planned improvement; there is none here either (inference from the code and docs; no cache module for addresses was found).
- On failure the order falls back to the tenant's default delivery fee, so this is a quality and latency risk, not a correctness one.

### D6. Concurrency and failure isolation

- One failure domain: a bug in a report, a template, an export or a webhook handler can exhaust memory or concurrency for checkout. The `TenantMismatch` metric is "any value is critical", and everything that touches tenant data shares its code path.
- The per-tenant request limiter (`rate_limit.check_request`) fails open by design, so it cannot be the only protection.

### D7. Growth in what the core is asked to be

Pending requests and ideas in `TODO.md` and `FUTURE_RELEASES.md` that would land in the core if no boundary exists: usage metering (already decided to live elsewhere), payment reminders, sales reports, prep reminders, push notifications, carrier labels, loyalty, consent records, conversion attribution, cohort/LTV/P&L, payment webhooks. Of these, seven are asynchronous, scheduled or read-heavy and have no business sharing checkout's pool.

## 3. What is already well-contained (do not "fix")

These look like candidates but are not drivers:

| Area | Why it is fine where it is |
|---|---|
| Per-tenant request limiter | One atomic DynamoDB increment per request; in-process by design; fails open on purpose. |
| Metrics | CloudWatch Embedded Metric Format: a stdout line, no API call, no latency. |
| DAO record cache | In-memory TTL, per tenant, per container; only for hot, rarely-changing records. |
| Audit writes | Part of the same `TransactWriteItems` as the action they record (`audit.op(event)`), so the log cannot disagree with the data. |
| Payment duplicate claim | `PaymentClaims` row + `Payment` in one transaction. Any split of payment creation must keep it one transaction. |
| Stock block on insufficient stock | Atomic with order creation so two simultaneous orders cannot both take the last unit. |
| Staff session check | Re-checked in full (session, user, tenant, role) on each call so a revoke takes effect at once. A remote auth service would put a network call on every request. |

## 4. Constraints any move must respect

1. **Compatibility rule** (`CLAUDE.md`): routes, payloads, token formats (`X-Order-Token`, `<exp>.<scope>.<hmac>`, `X-Pay-Link-Token`), platform env var names and base table names stay compatible with `sw-db-lambda`, because Sweet Vanilla moves onto this backend later and `nahoana-core-front`'s `backend-swdb` adapter talks to it unchanged.
2. **V2 contract is the source of truth** and is generated from the code (`scripts/build_contract.py`, checked by `tests/test_api_contract_v2.py`). A route that leaves the core must leave the contract through the contract's own process (a version row, the `Deprecation` / `Sunset` / `410 API_ROUTE_RETIRED` mechanism of section 2), not silently.
3. **A request is for exactly one tenant, decided by the credential.** Every new piece must resolve the tenant the same way and never trust a `tenant_id` from a payload or a queue message without re-checking it against the registry.
4. **No Sweet Vanilla resources** are touched from this repo. New functions get new names, roles and queues.
5. **No secrets or AWS identifiers in committed files.** The documents here name no account IDs, ARNs or keys.
6. **Hand-run deployment** (`./build_lambda.sh`, prod approval prompt) is the current process and CI/CD is deliberately postponed. Every new function adds to the manual deployment work; this is a real cost in 05.
