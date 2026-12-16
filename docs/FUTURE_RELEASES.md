# Future releases

Work the owner has deliberately postponed. Each entry says why it waits and where its context is. When one is scheduled, move it into a phase record under `docs/multi-tenancy/` and delete it here.

## Platform lifecycle (Phase 7 leftovers, owner decisions 2026-12-15)

| Item | Why it waits / note | Context |
|---|---|---|
| **Adding a GSI (or another table change) to a table that already holds several tenants' data** | Needs a plan before the first need arises, see below. | this file |
| Point-in-time recovery on table creation | Belongs to a different Lambda (platform operations). | `PHASE_07_TENANT_LIFECYCLE.md` 7.7 |
| Single-tenant restore procedure (restore to a new table, copy back one `tenant_id` partition) | Same. | 7.7 |
| Tenant key rotation (90-day flag is built; the consumers' confirmation, 7.Q3, and the overlap question, 7.Q5, are open) | Same. | 7.7, "Rotating a tenant's keys" |
| Tenant create and settings changes through the API | Scripts (`provision_all.py`, `tenant_settings.py`, `tenant_users.py`) are enough for now. | `HOWTO_CREATE_TENANT.md` |
| CI/CD | Every deployment is `./build_lambda.sh`, by hand, with the prod approval prompt. | `CLAUDE.md`, Lambda Deployment |
| Offboarding bucket access and expiry (7.Q6): who may read exports, whether and when they expire, CloudTrail on reads | The owner is the only admin of the AWS account. | 7.8 |
| Service-account operators | A named operator's token is used meanwhile. | `TENANT_LIFECYCLE_DESIGN.md` D6 |
| `pending` tenant state (provisioned but not live) | Not needed before the first external tenant. | `TENANT_LIFECYCLE_DESIGN.md` D5 |
| Migration runner (`scripts/migrate_all_tenants.py`) | Tables are shared, so most changes are one change for everyone; build it when a second tenant-wide backfill is needed. | roadmap Phase 7 |

## Adding a GSI after several customers are onboarded

**The situation.** All tenants share each table (`nh_Orders`, ...), keyed by `tenant_id`. A new GSI on a table is therefore one change that touches every tenant's rows at once, and the table is live.

**What the code does today.** `POST /api/platform/setup-db` only creates missing tables (`_ensure_table` in `src/business_logic/db_setup.py`): a table that already exists is skipped, so **a GSI added to a model is not added to an existing table**. Queries on it would fail on prod until the index exists. That is the gap to close before the first such change.

**Points the plan must cover** (to decide when the need appears):
1. **Mechanism:** a DynamoDB `UpdateTable` that adds the index (one GSI per call, the table stays available; the index backfills on its own in the background and can take a long time on a big table). Run it from a script or a migration step, never from a request handler, and check the index is `ACTIVE` before any code that queries it is deployed.
2. **Order:** create the index first, deploy the code that uses it second, so the old code keeps working. Rolling back means deploying the old code; the index can stay.
3. **Cost and limits:** an index doubles the write cost of the attributes it projects; DynamoDB allows 20 GSIs per table; project only what the query needs.
4. **Tenants with no value:** a record that lacks the new key attribute is simply absent from the index. A backfill (set the attribute on old rows, per tenant, resumable) is only needed if old rows must appear in it. That backfill is where the migration runner earns its place.
5. **Tenant isolation:** the new index's partition key must keep `tenant_id` in it (or the query must filter on it), like the existing indexes, so one tenant can never read another's rows through it.
6. **Test first:** apply to the `nh_test_*` tables, run the isolation suite and `tests/test_tenant_isolation.py` against it, then prod.
7. **Setup script (done for one named index: `scripts/add_gsi.py`; still open: have `setup-db` report missing indexes):** extend `setup-db` (or add `scripts/add_gsi.py`) so an index declared on a model but missing from an existing table is reported, and created on request. Today it is not even reported.

## From earlier phases (found by reading the phase records and TODO.md, 2026-12-15)

Items the records list as not built or deferred, and that are not blocking go-live. Items that **must** be done before go-live are in `docs/PROD_GO_LIVE_CONFIGURATION.md` and `TODO.md`, not here.

| Phase | Item | Note | Context |
|---|---|---|---|
| 4 | Record-level permissions | Deferred by `nahoana-tenant-admin` (4.Q6): no use case yet; roles stay per route. Reopen when a tenant brings a concrete example. | Phase 4, 4.Q6 |
| 4 | Test that calls every route as each role | Covered by the route-table coverage test plus targeted role checks, not by calling all routes as each role. | Phase 4 exit criteria |
| 5 | `tenant_settings.py` help text for the new tax fields | Shown only in one note. | Phase 5 |
| 6 | CloudWatch dashboard per tenant | Infrastructure; the metrics exist. | Phase 6 |
| 6 | Per-tenant isolation of Lambda concurrency | Reserved concurrency is shared by all tenants: the live check showed a quiet tenant losing requests to the Lambda throttle while another was flooded. The per-tenant limiter does not cover this. | Phase 6 live check, roadmap capacity note |
| Fork | Client ownership check on `POST /api/orders/create` (admin-supplied `client_id` is trusted) | Low priority; needs its own design. | `TODO.md` |
| Fork | `DYNAMODB_HOST` is read from env var `host` | Does not affect prod. | `TODO.md` |
| Fork | `sw-db-lambda` request docs left behind at fork time | Decide whether they are requests to this backend. | `TODO.md` |

The product ideas inherited from `sw-db-lambda` (inventory, reporting, loyalty, carrier integrations, SQS worker and the others) stay in `TODO.md` under "Open items carried over from sw-db-lambda"; they are not multi-tenancy work.

## Future phases that move to their own repository

| Phase | What | Why separate | What this repo does meanwhile |
|---|---|---|---|
| **Payment reminders and overdue handling (scheduled job)** | A daily job that finds orders with an unpaid instalment due soon or overdue (`payment_schedule`: `due_date`, `overdue`, `overdue_amount`, built in this repo), mints a pay link, sends the reminder email and records that it sent one. | A Lambda in this repo only runs when a request arrives, and a reminder must go out when no request is happening, so it needs a scheduled trigger (EventBridge rule) and its own failure handling. It belongs with the worker repo. | The API computes and exposes everything the job needs. Per tenant: `features.payment_due_dates`, `partial_payment.schedule`, `partial_payment.due_days_before`. Open for the job: reminder timing (days before due, repeat interval), a sent-reminders record so nothing is emailed twice, a per-tenant opt-out, which email template and language, and an `overdue` metric. |
| **8: Usage metering and billing data** | A monthly record per tenant of orders, payments (count and volume), emails and API calls, with a platform report and CSV. | A different Lambda keeps metering failures out of customer requests and keeps this repo free of counters and a usage API. **It needs its own repository, and that repository does its own analysis of the work needed** (measures, month boundary, idempotency, cost, corrections, report consumers, its role and read access) before anything is built. | Nothing. It keeps the metrics (`Requests`, `OrdersCreated`, `PaymentsCreated`, `EmailsSent`, `EmailsFailed`, `EmailsCapped`) and the tenant-stamped records stable. Contract and open questions: [PHASE_08_USAGE_METERING.md](multi-tenancy/PHASE_08_USAGE_METERING.md). |

## Inherited designs and requests not built (reviewed 2026-12-15)

Built 2026-12-16 and removed from this list: inventory management (`docs/INVENTORY_MANAGEMENT_REQUEST.md`; stock counts with sign-off, the atomic block and the stale-draft release followed on 2026-12-16 in `docs/INVENTORY_STOCK_COUNT_REQUEST.md`; left for later: per-option availability, a scheduled trigger for the stale-draft release, writing the opening count in the item's own transaction, the console's report page), partial-payment schedule (due dates and reminders stay for the worker repo), item in several categories, customization groups at category level (`docs/ITEM_MULTI_CATEGORY_REQUEST.md`, `docs/new/CUSTOMIZATION_GROUP_LIBRARY_REQUEST.md`).

Found by comparing the docs inherited from `sw-db-lambda` with the code. None has code in this repo.

| Item | Source doc | Note |
|---|---|---|
| Payment intent: shop front adoption | `docs/PAYMENT_INTENT_MINIMUM_DEPOSIT_PROPOSAL.md` | Built here (contract 7.38). Remaining: `sw-ecom-lambda` / `core-front` must call `POST /api/pay-link/<invoice_id>/intent` before charging and send `intent_token` when recording; until then payments are checked after the fact and flagged. Optional later: refuse a payment with no intent, and an amount check on staff-entered payments with a manager override. |
| Requests never copied from sw-db-lambda | sw-db-lambda `docs/` (untracked there) | Cohort report, consent record, conversion funnel, customer LTV, payment idempotency, profit/loss, reporting, username update. Decide per request whether it applies, then copy and design. Payment idempotency: check what it asks beyond the atomic duplicate-transaction claim. |
| Product ideas | `TODO.md` `[idea]` items | waitlist/sold-out, bulk order status, soft-delete recovery, signed tracking URL, push notifications, SQS worker, shift/business hours, loyalty, favorites/reorder, carriers, sales/prep-reminder emails, cohort/product/discount analytics, Quart to Starlette. |

## Considered and dropped: Quart to Starlette (2026-12-15)

Measured on the current build: the Quart-only dependencies are about 3.8 MB installed (about 1 MB of the 4.1 MB zip) and `import quart` costs about 340 ms once per cold container; warm requests gain nothing. The move is not mechanical any more: route registration (`nh_blueprint.py`, `api_lifecycle.py`), the route-to-role table and the ecom allowlist are keyed by Werkzeug rule strings (`<user_id>`, Starlette writes `{user_id}`), `g` is used in about 20 files, and 32 of 47 test files use the Quart app. A wrong rule key silently gives a route the wrong access rule. Not worth it. The Quart dependencies cannot be dropped one by one either: `import quart` loads flask, jinja2, click, hypercorn, h2 and the rest unconditionally.

Done 2026-12-15: `aiohttp` was replaced by stdlib `urllib` in `address_calc.py` and removed from `requirements-prod.txt` (about 7 MB installed and about 540 ms import time gone). Cold start not yet measured on the test function.

## Analytics caching, per-user tokens (2026-12-15)

- **Analytics caching:** done in the small form: `GET /api/stats/...` results are kept per tenant for `ANALYTICS_CACHE_TTL_SECONDS` (default 60, 0 = off) in `src/handlers/analytics.py`. Redis, DAX or a pre-aggregated stats table only if one tenant's tables get large enough that the scans themselves are too slow.
- **Per-user tokens for third parties** (carrier APIs, partner portals): staff already have per-user sessions (Phase 4) and the storefront has scoped order and pay-link tokens, so a JWT migration is no longer the question. A new design is needed if an integration partner appears.
- **`DeliveryDateIndex`:** built (see `Order` model, `scripts/add_gsi.py`). On an environment whose `Orders` table already exists, run `python3 scripts/add_gsi.py --env-file <file> --model Order --index DeliveryDateIndex` once; until then the list falls back to the scan (a `[missing_index]` warning in the log).
