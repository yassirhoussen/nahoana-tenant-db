# 05. Roadmap and open questions

Order of work, what "done" means for each step, what can be stopped at, and the decisions only the owner can make. Effort labels are guesses (S: days, M: 1 to 3 weeks, L: more).

**Principle:** every step must leave the system working and be reversible by a setting or a redeploy, and must be worth stopping after. Steps 0 to 2 pay for themselves with no new function beyond a queue and one worker.

## Roadmap

### Step 0. Measure and prepare (S)

Nothing moves. The decisions below depend on numbers this analysis could not obtain.

| Do | Why | Done when |
|---|---|---|
| Read CloudWatch for each tenant: `Latency` p50/p95/p99 by route group, `Requests`, `Errors`, `RateLimited`, `EmailsSent`, `EmailsFailed` | Confirms or removes D1, D2, D6 | a one-page table in this folder: route group, p95, share of requests |
| Count rows per tenant in Orders, Invoices, Payments, Items, Clients | Sizes D2; tells whether C3 R1 or R2 is needed now | the largest tenant's counts written down |
| Time an order create and a payment create with and without the email | Quantifies D1 | milliseconds saved by queuing, from the test environment |
| Search the consumer repos for which verb of each duplicate route they call (`nahoana-tenant-admin`, `nahoana-core-front`, `sw-ecom-lambda`, `sw-admin-console`, `sw-shop-front-lambda`) | Precondition to retiring any of the 51 | a list: route, verbs actually used, by whom |
| Reconcile 237 documented entries with the contract header's 297 mounted pairs | The route inventory is only as good as the count | a note in 02 |
| Check import direction: does `models`/`dao` import from `handlers` or `business_logic`? | Decides whether the shared-library split is cheap | answer in 04 section 2 |
| Introduce a `notifier.send(message)` function in the core, inline only, and route the 11 email call sites through it | The seam for C1; zero behaviour change; one place to switch | all call sites use it; tests pass |

**Stop here if:** the measurements show no meaningful latency or load problem. The seam is still worth keeping.

### Step 1. Notification worker, step 1a (M) - [C1](03_CANDIDATES.md#c1-notification-worker)

Prerequisites: owner decision D1 (the plaintext token in the queue), D4 (queue and worker conventions).

- SQS queue + dead-letter queue (encrypted, short retention), worker Lambda, `EmailOutbox` table, role policy under `deploy/iam/`, alarms on dead-letter depth and on `EmailsFailed`.
- Core: `NOTIFY_MODE` setting; order, payment, inquiry and update emails enqueue when set to `queue`.
- Test environment first (`nh_test_*`, test functions), one tenant, then others; prod behind the existing approval prompt.

**Done when:** order create and payment create no longer contain an SES call (checked by a test that fails if `send_email` is called in the request path in queue mode); emails arrive; a forced SES failure ends in the dead-letter queue and an alarm; duplicate delivery does not send twice; metrics keep their names and `TenantId` dimension.
**Rollback:** set `NOTIFY_MODE=inline`.

### Step 2. Service credential and scheduler (S to M) - [C2](03_CANDIDATES.md#c2-scheduler)

Prerequisites: step 1 (jobs enqueue emails), decisions D2 (how satellites act) and D3 (credential design).

- Service credential kind with route allowlist, `X-Service-Tenant`, audit actor `system:<identity>` (04 section 3). Contract MINOR.
- Scheduler Lambda, `JobRun` table, per-tenant fan-out.
- First job: stale-draft release (route exists; nothing else needed). Second: payment reminders, with the sent-reminders ledger and a per-tenant switch **off by default**.

**Done when:** a Draft order that holds stock and has been untouched past `draft_hold_days` is cancelled by the job without anyone calling the route, once, with the audit event naming the scheduler; a re-trigger of the same window does nothing; a suspended tenant is skipped.
**Rollback:** disable the EventBridge rule.

### Step 3. Bounded reads and, if needed, the reporting service (S to L) - [C3](03_CANDIDATES.md#c3-reporting-service)

Prerequisites: step 0 numbers; the "adding a GSI" procedure in `FUTURE_RELEASES.md` agreed.

- R1 first, inside the core: date-bucket index on Orders, Invoices, Payments through `scripts/add_gsi.py` (index first, code second), then switch the dashboard and revenue routes from whole-partition reads to index queries. Measure.
- R2 only if reports still hurt checkout or the first R3 report is requested: move the 14 routes to a read-only function; strangler path from 04 section 5.
- R3 only with a concrete report that needs it (LTV, cohort).

**Done when:** a dashboard call for one week reads one week of records (verified by item counts logged in the test); the old path still answers; checkout latency is unchanged while a large report runs.

### Step 4. Platform operations Lambda (M to L) - [C4](03_CANDIDATES.md#c4-platform-operations-lambda)

Prerequisites: step 0; decision D5 (timing); the shared token format settled (04 section 4).

- Same code in a new function with the operator role; routes move through the strangler path; export and delete become jobs with a status route; PITR and single-tenant restore added here.

**Done when:** an export larger than the old in-memory limit completes; `enter` still produces a session the core accepts (e2e); the customer-facing function's role can no longer delete a tenant partition.

### Step 5. Webhook receiver, storefront events, carriers, push (as demand arises) - C5, C7, C8

Each is built outside from the start, with its own contract section. None is scheduled; each waits for a real need. C5 should be the first when a tenant takes live online card payments.

### Step 6. Alias retirement (S, one MAJOR release)

Prerequisites: step 0's consumer search; a deprecation period (the contract's `Deprecation` and `Sunset` headers).

- Mark each unused duplicate verb deprecated; sunset together; one contract MAJOR version row; remove from `route_roles.py`, the registry, `ECOM_ALLOWED_ROUTES` if listed.

**Done when:** 51 fewer routes, the generated contract updated, no consumer call answering `410` in the logs during the deprecation period.

This step is independent of steps 1 to 5 and can run first if the consumer search is quick. It is the cheapest simplification in this folder.

### Order summary

```
0 -> 1 -> 2 -> 3(R1) -> [3(R2/R3)] -> 4 -> 5 (as needed)
 \________________________________________/
        6 (alias retirement) any time after 0
```

CI/CD is postponed in `FUTURE_RELEASES.md`. By step 2 there are three deployables by hand, and by step 4 five. **Treat a build-and-deploy pipeline as a prerequisite of step 4**, or earlier if a deployment mistake happens.

## Decisions needed (owner)

| # | Decision | Options | Recommendation | Blocks |
|---|---|---|---|---|
| D1 | May a queue hold the plaintext order `access_token` (inside a rendered confirmation email) for a short time? | (a) yes with KMS, hours of retention, no body logging; (b) confirmation stays inline; (c) worker mints a derived link | (a), if accepted as a conscious exception to "never persisted" | Step 1 |
| D2 | How do satellites act on tenant data? | A core routes + service credential; B shared library; mix | A for writes, B read-only for reads (04 section 2) | Steps 2, 3 |
| D3 | Introduce a service credential kind as a MINOR contract change? | yes / no (then use B for jobs) | yes | Step 2 |
| D4 | Naming and repository layout: the new functions in this repo, or each in its own repo? `FUTURE_RELEASES.md` already says metering and the reminder job get their own repos | one repo with several functions / one repo per function / mixed | Worker and scheduler together in one **`nahoana-worker`** repo (as `FUTURE_RELEASES.md` implies for the reminder job); reporting and platform operations separate | Step 1 |
| D5 | When does platform operations move? | before the first external tenant / when an export would not fit / never | before the first external tenant (IAM separation) | Step 4 |
| D6 | One API contract document or one per function? | single merged / generated per function plus an index | generated per function plus an index (the generator already exists) | Steps 3, 4 |
| D7 | Is a Cognito-style identity service ever wanted? | yes (separate project) / no | no, outside this scope | none |
| D8 | Should the 51 duplicate verbs be retired at all? Some exist for callers that cannot send `PUT` or `PATCH` | retire the unused / keep all | retire only the verbs the consumer search shows unused; keep the method override | Step 6 |
| D9 | Do queue-based emails need a delivery status visible to staff (a console view of the outbox)? | yes / no | yes, it is the first record of non-inquiry emails and is nearly free once `EmailOutbox` exists | Step 1 scope |

## Open questions (facts this analysis could not establish)

| # | Question | Where to look |
|---|---|---|
| Q1 | How large is the largest tenant, and what are the real p95 latencies per route group? | CloudWatch, row counts (step 0) |
| Q2 | Which callers use which verb of each duplicate route? | the five consumer repos |
| Q3 | Does `models`/`dao` depend on `handlers` or `business_logic`? | import graph |
| Q4 | What does `PAYMENT_IDEMPOTENCY_BACKEND_REQUEST.md` ask beyond the atomic duplicate-transaction claim? `FUTURE_RELEASES.md` flags it; not resolved here | the request and `PaymentClaims` |
| Q5 | How are item images stored and served? | `item_management` image routes, storefront code |
| Q6 | Do any callers rely on `POST /api/notifications/order-confirmation` returning `success: true` meaning delivered? | admin console |
| Q7 | The 60-route gap between the contract's 297 mounted pairs and the 237 documented entries | `scripts/route_table.py` (errored in this analysis) |
| Q8 | Is there a Lambda timeout or memory pressure today during long calls (analytics, export)? | CloudWatch logs for timeouts and `Max Memory Used` |
| Q9 | What is the Lambda reserved-concurrency setting and which throttles has the core seen? | the Lambda configuration, `RateLimited` and throttle metrics |
| Q10 | Should the catalogue have a cacheable read-only public form for storefronts? (A separate idea, not analysed in N1.) | storefront traffic |

## What would change this plan

- A tenant with a large order history appears: bring step 3 forward.
- SES slowness or a missed-email complaint: step 1 first, regardless of the rest.
- An external tenant onboards: step 4's IAM separation before it.
- A second heavy or public integration (carrier, gateway): an API gateway in front of several functions becomes worth its cost; revisit 04 section 4.
- The count of functions passes three without a pipeline: stop and build one.

## Doc maintenance

When a step is scheduled, add a phase record under `docs/multi-tenancy/` (as `FUTURE_RELEASES.md` instructs) and remove the entry from `FUTURE_RELEASES.md`. When a candidate is decided against, move its section into "Not moving" in 03 with the reason. The pending Sweet Vanilla requests named in 03 C3 and C7 should be copied into this repo's `docs/` only when scheduled.
