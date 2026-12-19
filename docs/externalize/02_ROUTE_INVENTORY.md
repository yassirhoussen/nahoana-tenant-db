# 02. Route inventory and verdicts

Source: `API_CONTRACT_V2.md` V2-0.0.2, one `###` heading per method and path under "Resource reference". Counts were taken by script from those headings: **237 entries, 186 distinct paths**. The contract's header says 297 mounted method/path pairs; the 60 difference is not reconciled here (likely `/api/v1` aliases and registry-only routes counted once each in the reference). Reconcile it with `scripts/route_table.py` before any route is retired (that script errored when run for this analysis, so it was not used).

Verdict key:

- **Stays**: remains in the core, no change.
- **Stays + offloads**: the route stays and keeps its contract; part of its work moves behind it (usually an email or a read).
- **Moves**: the route leaves the core and is served by another function. Needs the migration path in [04](04_TARGET_ARCHITECTURE_AND_CONTRACTS.md).
- **Born outside**: does not exist yet; should be built outside the core from the start.

## 1. Resource groups

| Resource group | Entries | Verdict | Reason (short) | Detail |
|---|---:|---|---|---|
| Staff users, login and sessions | 23 | Stays (OTP/reset emails offload) | Session check is on every request's path; user data is tenant data. | [03 C1](03_CANDIDATES.md#c1-notification-worker), N2 |
| Tenant information (`/tenants/current`, `/tenants/public/<slug>`) | 2 | Stays | Tenant resolution; the console's login page. | |
| Clients | 10 | Stays | Core entity; merge is multi-record and rolls back. | |
| Items | 49 | Stays; 19 alias verbs retire | Catalogue, options, stock fields. Largest group, mostly duplicate verbs. | N1 |
| Categories | 16 | Stays; 4 alias verbs retire | Catalogue. | |
| Customization groups (library) | 7 | Stays | Part of order pricing and validation. | |
| Discounts | 14 | Stays; 4 alias verbs retire | Used inside order pricing. | |
| Markets | 6 | Stays (geocoding offloads, see C6) | Market create/update geocode once. | |
| Orders | 35 | Stays + offloads (emails, stale-draft trigger) | Pricing, status cascade, stock, access tokens. | C1, C2 |
| Preorders | 1 | Stays + offloads (confirmation email) | Client + order in one call. | C1 |
| Invoices | 14 | Stays; 3 alias verbs retire | Money record; resync and reconcile use order and payment data. | |
| Payments | 10 | Stays + offloads (receipt emails) | Atomic claim; refunds cascade. | C1 |
| Pay link (customer payment) | 4 | Stays | Single-use token reservation is an atomic conditional write. | |
| Inventory: stock movements | 1 | Stays | The append-only ledger is written inside order transactions. | |
| Inventory: stock counts | 3 | Stays (low-stock alert offloads) | Counts resolve into ledger rows. | C1, C2 |
| Delivery (`/delivery/estimate`) | 1 | Stays (geocoding cache, see C6) | Same pricing code as order create. | C6 |
| Order tracking | 1 | Stays | Tiny, read-only. | |
| Notifications and inquiries | 6 | Stays + offloads | Inquiry is saved in the core, emails go to the worker. 2 alias verbs retire. | C1 |
| **Analytics and reports** | **14** | **Moves** | Full scans on the shared pool. | [C3](03_CANDIDATES.md#c3-reporting-service) |
| Audit log (`/audit/events`, `/export`) | 2 | Read side may move; writes stay | Reads are paged scans or queries; writes are transactional with the action. | C3 (optional), N5 |
| **Platform: tenants (operators)** | **10** | **Moves** | Offboarding export/delete is long and memory-bound. | [C4](03_CANDIDATES.md#c4-platform-operations-lambda) |
| Service routes | 8 | Stays, except `setup-db` and `platform/audit/events` (2 move); 3 alias verbs retire | `health`, `versions`, `/` are the core's own. | C4 |
| (none) Payment webhooks | 0 | Born outside | Square/Helcim callbacks. | [C5](03_CANDIDATES.md#c5-webhook-receiver) |
| (none) Scheduled jobs | 0 | Born outside | Nothing runs without a request. | [C2](03_CANDIDATES.md#c2-scheduler) |

Totals if all verdicts are applied:

| | Entries |
|---|---:|
| Documented today | 237 |
| Move out (analytics 14, platform tenants 10, `setup-db` 1, platform audit 1) | -26 |
| Move out if the audit read side also moves | -2 |
| Retire as duplicate verbs (51, minus overlap with the moved routes, none of the moved ones are duplicated) | -51 |
| **Remaining in the core** | **160 (158 if audit reads move)** |

The honest reading: externalizing removes about 11% of routes and alias retirement removes another 21%. The load and failure benefits come from moving the work behind the routes that stay (C1, C2), which this table does not show.

## 2. The routes that move

### 2.1 Analytics and reports (14) to the Reporting service

All `GET`, all read-only, all `MANAGER` or above (a `VIEWER` sees reduced totals).

```
/api/stats/dashboard                       /api/stats/stats/orders-per-client
/api/stats/revenue                         /api/stats/stats/orders-per-item
/api/stats/revenue-by-source               /api/stats/stats/orders/advanced
/api/stats/by-market                       /api/stats/stats/repeat-customers
/api/stats/stats/average-order-value       /api/stats/stats/revenue-per-client
/api/stats/stats/order-value-distribution  /api/stats/stats/revenue/by/<period>
/api/stats/stats/status-distribution       /api/stats/stats/top-items/by/<period>
```

Quirk worth fixing on the way: the path `/api/stats/stats/...` repeats `stats`. The contract keeps it for compatibility; the new service should serve both the old and a clean path (`/api/reports/...`) during the transition.

### 2.2 Platform operations (12) to the Platform Lambda

```
GET  /api/platform/tenants                          POST /api/platform/tenants/<id>/offboard
GET  /api/platform/tenants/<id>                     POST /api/platform/tenants/<id>/export
POST /api/platform/tenants/<id>/enter               POST /api/platform/tenants/<id>/delete
POST /api/platform/tenants/<id>/suspend             POST /api/platform/tenants/<id>/keys
POST /api/platform/tenants/<id>/reactivate          POST /api/platform/tenants/<id>/keys/<key_id>/revoke
POST /api/platform/setup-db                         GET  /api/platform/audit/events
```

Two caveats:

- `POST .../enter` returns an operator session scoped to a tenant. Check how the operator then calls tenant routes (against the core). The Platform Lambda must keep issuing the token the core accepts. See [04](04_TARGET_ARCHITECTURE_AND_CONTRACTS.md), "Operator sessions".
- `suspend` / `reactivate` change the state the **core reads on every request** (suspended tenant: keys answer `401`, writes `403 TENANT_READ_ONLY`). Writing that state from another function is fine; the core's registry cache (60 s TTL) must keep working, which is why the registry table stays shared.

### 2.3 Optional: audit reads (2)

`GET /api/audit/events`, `GET /api/audit/events/export`. Only move if export grows heavy. See [03 N5](03_CANDIDATES.md#n5-audit-log).

## 3. Alias routes (51) to retire

Counted as extra HTTP verbs on a path that already has another verb in the same resource. This is **simplification without any new function**.

| Resource | Extra verbs | Pattern seen in the contract |
|---|---:|---|
| Items | 19 | `POST` and `PUT` for `update/<id>`, `update/<id>/<status>`, `update/category`, `bulk-update`, `update-item-*`, `deactivate/...`, customization-group and choice routes |
| Orders | 12 | same pattern (the base handler also accepts any of them through a method override: `base_handler.py` notes "same URL and view for callers that can't send PUT and PATCH") |
| Categories | 4 | `update`, `update/.../status/...`, `bulk-update`, `bulk-upsert` |
| Discounts | 4 | same |
| Invoices | 3 | |
| Service routes | 3 | `/api/health` answers `GET`, `POST`, `PUT`, `DELETE` |
| Clients | 2 | `add-note`, `update/<id>` |
| Notifications and inquiries | 2 | `inquiries/<id>/status` as `POST`, `PUT`, `PATCH` |
| Markets | 1 | |
| Customization groups (library) | 1 | |

Why they exist: the contract notes some callers cannot send `PUT` or `PATCH` (proxies, firewalls, some languages). So the alias is partly deliberate. **Do not retire any until the consumer repos are searched** for which verb each one calls. Safe order: (1) instrument (log which verb each caller uses for a month, `X-Request-Id` and route are already logged); (2) mark the unused verb `Deprecation` via the route registry; (3) retire after the sunset date. This is a MAJOR contract change per the contract's own versioning rule, so batch them into one release.

`GET /api/health` answering `POST`, `PUT`, `DELETE` looks accidental, not a caller need; it can go first.

## 4. Routes that stay but change inside

| Route | What moves behind it | Contract change |
|---|---|---|
| `POST /api/orders/create`, `POST /api/preorders/create` | confirmation email: enqueue instead of send | none |
| `PUT /api/orders/update/<id>`, `.../items`, `.../tip` | update email: enqueue | none |
| `POST /api/payments/create`, `POST /api/pay-link/<id>/payments` | internal notice and customer receipt: enqueue | none |
| `POST /api/notifications/inquiry` | the two inquiry emails: enqueue; `internal_email_status` / `customer_email_status` get updated by the worker | none (status values already `pending` / `sent` / `failed`) |
| `POST /api/notifications/order-confirmation` | enqueue; today it returns `{success, email}` synchronously | **possible**: the answer can only say "queued". Decide whether callers rely on `success` meaning delivered. |
| `POST /api/users/forgot-password`, `resend-otp`, `login` (MFA email) | OTP and reset emails | keep inline in step 1 (see 03 C1) |
| `POST /api/orders/release-stale-drafts` | called by the scheduler | none; add a service credential (see 04) |
| `GET /api/items/low-stock` | scan; could read from a maintained view | none |
