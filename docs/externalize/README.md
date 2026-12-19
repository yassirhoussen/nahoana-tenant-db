# Externalizing work from `nahoana-tenant-db`

**Status:** analysis and proposal. Nothing here is built or decided. Every move needs an owner decision (section "Decisions needed" in [05](05_ROADMAP_AND_OPEN_QUESTIONS.md)).
**Written:** 2026-12-18, against `API_CONTRACT_V2.md` **V2-0.0.2** and the code at that date.
**Goal:** make this API smaller and simpler so it does not become the bottleneck, without breaking the V2 contract or the compatibility rule (`sw-db-lambda` callers, `nahoana-core-front`'s `backend-swdb` adapter, the token formats).

## Reading order

| # | Document | What it answers |
|---|---|---|
| 01 | [Current state and drivers](01_CURRENT_STATE_AND_DRIVERS.md) | What in the code makes the single Lambda a risk today, with evidence. |
| 02 | [Route inventory](02_ROUTE_INVENTORY.md) | Every resource group in the V2 contract with a verdict: stays, moves, splits. |
| 03 | [Candidates](03_CANDIDATES.md) | One section per potential move: what moves, what stays behind, coupling, risks, verdict. Includes what must **not** move. |
| 04 | [Target architecture and contracts](04_TARGET_ARCHITECTURE_AND_CONTRACTS.md) | The boundaries, how the new pieces talk to the core, the contract and security impact. |
| 05 | [Roadmap and open questions](05_ROADMAP_AND_OPEN_QUESTIONS.md) | Order of work, exit criteria per step, the decisions only the owner can make. |

## The answer in one page

The V2 contract documents **237 route entries** (the contract's header counts 297 mounted method/path pairs; the 60 difference was not reconciled here, probably aliases). Of the 237, **51 are duplicate verbs** on a path that already exists (`POST` and `PUT` for the same update, and so on), so there are **186 distinct paths**.

Moving routes out shrinks the route count only a little (26 routes, about 11%). **The route count is not the problem.** What makes the core a bottleneck is the *work* it does inside the request path or on the shared Lambda's concurrency, and that work is not mostly in the routes:

1. **Emails are sent inline.** Every "fire-and-forget" email is a blocking SES call awaited inside the request (no queue, no task, no retry). 11 call sites, including order create, payment create and order update.
2. **Reports read a tenant's whole history per request** (`/api/stats/*`, 14 routes: every order, invoice, payment, item and client of that tenant, all pages, aggregated in Python), on the same reserved concurrency and memory as checkout.
3. **Tenant export and deletion** read a whole tenant into one Lambda's memory.
4. **Nothing runs on a schedule**, so every time-based feature (stale-draft release, payment reminders, sales reports, prep digests) is blocked or waits for a trigger that does not exist.
5. **Geocoding** (shared, rate-limited Nominatim) sits in the order-pricing path.

### Recommended moves (in priority order)

| Priority | New piece | Takes from the core | Core route change |
|---|---|---|---|
| 1 | **Notification worker** (SQS + Lambda) | all email sending, templates, per-tenant email caps; later push | none; the 1 route that sends (`POST /notifications/order-confirmation`) now enqueues |
| 2 | **Scheduler** (EventBridge + Lambda) | the triggers for stale-draft release, payment reminders, low-stock digest, prep digests, sales reports | none; calls existing routes with a service key |
| 3 | **Reporting service** (read-only Lambda) | the 14 `/api/stats/*` routes, audit export, and the pending cohort/LTV/funnel/P&L requests | `-14` (retired through the V2 deprecation mechanism) |
| 4 | **Platform operations Lambda** | 10 `/api/platform/tenants/*` routes, `setup-db`, platform audit, export/delete/offboard, key rotation, GSI and migration tooling | `-12` |
| 5 | **Webhook receiver** (new capability, not a move) | nothing today; adds Square/Helcim reconciliation without growing the core | none |

### Stays in the core (do not move)

Orders, preorders, invoices, payments, pay links, the inventory ledger, discounts, clients, items, categories, customization groups, markets, order tracking, delivery pricing, staff sign-in and sessions, tenant resolution, rate limiting, and the **writes** to the audit log. Reason: each of these is either one atomic transaction (payment claim + payment, stock block + order, audit event + the action it records) or sits on every request's path. Splitting them adds a network hop to the money path and moves the invariants out of the one place that enforces them. Detail in [03](03_CANDIDATES.md), section "Not moving".

### The simplification that does not need a new Lambda

Retire the **51 duplicate-verb routes** (Items 19, Orders 12, Categories 4, Discounts 4, Invoices 3, Service 3, Clients 2, Notifications 2, Markets 1, Customization groups 1) through the existing deprecation headers, once the consumers confirm which verb they use. This removes more routes than any extraction does, with no new infrastructure. See [02](02_ROUTE_INVENTORY.md), "Alias routes".

## What this analysis did not do

- It did not measure latency, cost or cold starts; the drivers in 01 come from reading the code, not from production metrics. The first step of the roadmap is to measure (CloudWatch already has `Latency`, `Requests`, `Errors`, `EmailsSent`, `EmailsFailed`).
- It did not read consumer repos (`nahoana-tenant-admin`, `nahoana-core-front`, `sw-ecom-lambda`) to see which of the alias routes they call. That is a precondition for any route retirement.
- It did not read `docs/PAY_LINK_*`, `docs/ORDER_SELF_SERVICE_*` or the Sweet Vanilla `docs/` in full; it used the V2 contract, `CLAUDE.md`, `FUTURE_RELEASES.md`, `TODO.md`, the phase records for 7 and 8, and the code.
- The eight Sweet Vanilla requests that were never copied here (`COHORT_REPORT`, `CONSENT_RECORD`, `CONVERSION_FUNNEL`, `CUSTOMER_LTV`, `PAYMENT_IDEMPOTENCY`, `PROFIT_LOSS`, `REPORTING`, `USERNAME_UPDATE`, in `sw-db-lambda/docs/`) were read at the opening paragraphs only. Where one of them changes a verdict, 03 says so.
