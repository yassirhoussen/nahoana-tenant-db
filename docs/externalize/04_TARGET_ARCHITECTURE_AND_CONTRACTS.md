# 04. Target architecture and contracts

How the pieces in [03](03_CANDIDATES.md) fit together, how they reach tenant data, and what each does to the V2 contract. Everything here is a proposal to be decided, not a description of built code.

## 1. Target shape

```
 storefronts / console / operators
            |
            v
   +------------------------+        enqueue (email, push)        +--------------------+
   |  nahoana-tenant-db     | ----------------------------------> | Notification worker|--> SES
   |  COMMERCE CORE         |                                     |  (C1)              |
   |  clients, items, orders| <--- service credential ---+        +--------------------+
   |  invoices, payments,   |                            |                  ^
   |  pay links, inventory, |                            |                  | enqueue
   |  staff auth, audit     |                  +---------+---------+        |
   |  writes, delivery,     |                  |  Scheduler (C2)   |--------+
   |  tenant registry       |                  |  EventBridge ->   |
   +-----------+------------+                  |  per-tenant jobs  |
               |  shared tables                +---------+---------+
               |  (read-only for satellites)             | reads
               v                                         v
   +------------------------+              +-----------------------------+
   | DynamoDB (tenant_id    | <----------- | Reporting service (C3)      |
   | partitioned tables)    |  read-only   | own rollup tables           |
   +-----------+------------+              +-----------------------------+
               ^
               | operator role (write, delete, restore)
   +-----------+------------+              +-----------------------------+
   | Platform operations    |              | Webhook receiver (C5)       |
   | Lambda (C4)            |              | public, signature-verified  |
   +------------------------+              | -> queue -> core            |
                                           +-----------------------------+
```

Rules the picture encodes:

1. **The core is the only writer of commerce state** (orders, invoices, payments, stock, clients, catalogue). Everything else either reads it or asks the core to change it.
2. **Satellites that only read** (reporting) read the tables directly with a **read-only** role. No HTTP hop, no new write path.
3. **Satellites that need to change commerce state** (scheduler cancelling stale drafts, webhook recording a payment) call the **core's routes** with a service credential. Invariants (atomic claim, stock block, status cascade, audit) then stay enforced in one place.
4. **The platform operations Lambda is the exception**: it writes to registry tables and deletes tenant partitions with an operator-only role. It never writes commerce records except by deleting a whole tenant.
5. Every message and every call carries the tenant, and every receiver **re-validates** it against the registry; nothing is trusted because it came from a queue.

## 2. How satellites act on tenant data (the main decision)

Three ways a second function can touch tenant data. This is the one choice that shapes the cost of everything else.

| Approach | Description | Pros | Cons |
|---|---|---|---|
| **A. HTTP to the core with a service credential** | New credential kind; the caller names the tenant explicitly. | Invariants stay in one place; no model copies; audit shows the actor. | One more hop; the core's load includes the satellite's calls (small); the core must expose any route a satellite needs. |
| **B. Shared library** | A package (`nahoana-core-lib`: models, DAOs, `tenant_context`, tenant settings) imported by every function; satellites run business logic in-process under `tenant_scope(tenant)`. | No hop; reuses tested code; the business logic is already request-context-free ("nothing here knows `request` or `g`"). | Every function must be deployed whenever the library changes a model; **a second writer to the same tables**, so invariants can be bypassed or drift; the library becomes the real coupling. |
| **C. Direct table access with its own code** | Each satellite writes its own table code. | Independent. | Duplicates models and, worse, tenant isolation; the `TenantMismatch` safeguard (`check_tenant_items`) would have to be rebuilt in each. **Not recommended.** |

**Recommendation:** use **A for writes, B (read-only) for reads.**

- Reads: the reporting service and the scheduler import the model and DAO layer from a shared package, read-only, behind a read-only IAM role. They get `tenant_scope()` and the tenant-key guard for free, which is the property that matters most for isolation.
- Writes to commerce state: always through the core's routes (A).
- Writes to a satellite's *own* data (email outbox, job runs, rollups, consent records): direct, since it is theirs.

**Needs before step 2 of the roadmap:** extract `src/core/`, `src/models/`, `src/dao/`, `src/services/dynamodb_service.py`, `src/utils/tenant_context.py` and the settings loader into an importable package with its own version. Today `src/core/` already holds the generic pieces (API, security, model helpers), which suggests the seam exists; the settings module (1,259 lines) and the models are the larger part. **Not verified:** how many imports cross from `models`/`dao` back into `handlers` or `business_logic` (which would block the split). Check with an import-graph tool before committing to B.

## 3. The service credential

**What it is:** a fifth credential kind in section 3 of the contract. Proposed rules:

| Property | Proposal |
|---|---|
| Header | `X-API-KEY: <service key>` plus `X-Service-Tenant: <tenant_id>` (the one place a tenant is named by the caller, allowed **only** for this key kind) |
| Scope | an explicit allowlist of method + route per service identity (`scheduler`, `webhook`), the same default-deny model as `ECOM_ALLOWED_ROUTES` |
| Tenant check | the named tenant must exist and be `active` (a suspended or offboarding tenant: refuse), re-read from the registry, same 60 s cache as everything else |
| Rate limit | its own bucket per service identity, so a job storm cannot eat a tenant's `requests_per_minute` |
| Audit | every write records the actor as `system:<identity>` instead of a user, using the existing audit mechanism |
| Rotation | the platform key rotation flow (C4); keys stored hashed like tenant keys |
| Never | never accepted by customer-facing storefront routes; never grants role above what the allowlist names |

**Contract effect:** MINOR (new credential, new header, nothing existing changes). **Do not reuse a tenant admin key** for this: the plaintext tenant keys live only in the operator's `.tenant-keys/` files and in the tenants' own back ends, and a platform-owned function that needs a copy of every tenant's admin key is the wrong trust shape.

**Alternative:** if the scheduler runs the business logic in-process (approach B for that job), it needs no service credential, only the write role. That is acceptable for jobs that are themselves part of a core use case (release-stale-drafts calls `cancel()`), but only if the library is the *same code at the same version* as the core. Prefer the credential for anything new, as it keeps one writer.

## 4. Credentials in a satellite

A satellite that serves HTTP (reporting, platform operations, webhook receiver) must authenticate callers. Options:

| Option | Notes |
|---|---|
| **Front it with the core's gateway** | Callers still hit one URL and one `X-API-KEY`; the core resolves key, session, tenant and role, then forwards (proxy) to the satellite with the resolved identity as a signed internal header. Satellite trusts only the core. Least work for consumers and for the contract. Adds a hop and keeps the core in the path of every report call (but only as a thin proxy). |
| **Satellite verifies by itself** | Needs the key hash table, the session table and the registry (read-only) and the role table (`route_roles`). Duplicates the access-control code (`src/core/security/`), which is generic enough to share through the library. Consumers get a new base URL. |
| **Separate gateway** (API Gateway or CloudFront routing by path) in front of both | Cleanest URLs, no proxy hop; the infrastructure exists nowhere today (current deployment is Lambda Function URLs). |

**Recommendation for reporting:** *satellite verifies by itself* using the shared security code, with a path-based route in front so the consumer URL is unchanged. For platform operations the credential is the platform key and an operator session; these already live in tables only the platform side reads, so a separate function is natural. For the webhook receiver: no API key; provider signature only.

**Operator sessions:** `POST /api/platform/tenants/<id>/enter` returns a session the operator then uses on tenant routes (in the core). Both functions must therefore accept the same token format and the same session table, or `enter` must keep minting for the core's format. This is a hidden coupling; test it end to end (the e2e scripts in `scripts/e2e`) before moving the route.

## 5. Strangler path: moving a route without breaking callers

For every route that moves (analytics, platform), use the contract's own tools so no consumer breaks silently:

1. **Build the new endpoint** in the satellite, same path, same request and response.
2. **Route the old path to it.** The core keeps the route registered but forwards (proxy) to the satellite, or the front gateway routes by path. Callers notice nothing; the contract text is unchanged.
3. **Announce.** Add a contract version row (MINOR if only the host changes for new callers; MAJOR when the route is retired). Mark the old route deprecated in the route registry so it answers `Deprecation`, `Sunset` and `Link: <replacement>; rel="successor-version"`.
4. **Retire.** After the sunset date, the core answers `410 API_ROUTE_RETIRED` with `data.replaced_by` naming the new location. This is already how the contract says retirements work (section 2).
5. **Remove the code** from the core, and the route from `ECOM_ALLOWED_ROUTES` and the route-to-role table (`src/config/route_roles.py`), whose entries are keyed by exact Werkzeug rule strings. Check the coverage test fails if one is left behind; a wrong key silently gives a route the wrong access rule (the reason the Starlette move was dropped).

The contract is generated from the code (`scripts/build_contract.py`) and tested (`tests/test_api_contract_v2.py`). After a route leaves, the generated reference must either drop it or point to the satellite's own contract. **Decide whether each satellite has its own `API_CONTRACT_V2`-style document or one shared document** (see 05, decision D6); two generated documents are easier to keep true than one hand-merged document.

## 6. Contract impact summary

| Change | Contract version | Callers affected |
|---|---|---|
| New service credential kind and header (section 3 of the contract) | MINOR | none (internal) |
| Emails queued: `POST /api/notifications/order-confirmation` answers "queued" | MINOR or MAJOR (if a caller relies on `success` meaning delivered) | admin console, storefronts: check |
| Order and payment emails no longer block: faster, no shape change | none | none |
| Optional `attribution_source` on orders, `cost_price` on item options | MINOR | storefronts (optional field) |
| 14 analytics routes served by the reporting service | MINOR (new location) then MAJOR (old path retired) | admin console |
| 10 platform routes + `setup-db` + platform audit in the platform Lambda | MINOR then MAJOR | operator tooling only: `scripts/`, `postman/`, `HOWTO_PLATFORM_OPERATORS.md` |
| 51 duplicate verbs retired | MAJOR (one batch) | every consumer: must be found first |
| New webhook endpoints (public) | MINOR, documented in the satellite's contract | provider configuration |

The compatibility rule (`sw-db-lambda`-shaped callers, token formats) is not touched by any of these: no route used by the storefronts is moved, and the three token formats stay in the core.

## 7. Cross-cutting concerns for every new function

| Concern | Rule |
|---|---|
| **Tenant isolation** | Receive tenant from the credential or from a verified message; load the tenant from the registry; run everything under `tenant_scope()`; keep `check_tenant_items`. Test with the existing isolation suite (`tests/test_tenant_isolation.py`) extended to each satellite. |
| **IAM** | One role per function, least privilege. Reporting: read-only on tenant tables and the registry, read/write on its own tables. Worker: send on SES, read/write on `EmailOutbox`, consume its queue. Scheduler: read on the registry, send to queues, read/write `JobRun`. Platform: the only role with delete and the offboarding bucket. Role policy files go under `deploy/iam/` like the existing ones. |
| **Secrets** | Each function gets only what it needs: `PAY_LINK_TOKEN_SECRET`, `ORDER_LINK_TOKEN_SECRET` and the key-hash pepper stay in the core unless a candidate explicitly needs them (C1 step 1b). Never in a committed file. |
| **Metrics** | Same namespace and dimensions (`Nahoana/TenantDb`, `TenantId`), same metric names, so alarms and Phase 8 keep working; add per-function `Errors` and `Latency`. Alarm definitions go in `deploy/cloudwatch/alarms.yaml`. |
| **Request tracing** | Pass `X-Request-Id` through proxies and put it in queue messages, so a customer-visible problem can be followed from request to email to SES. |
| **Configuration** | Per-tenant settings stay in the tenant record. New settings (for example `notify`, `jobs.*`) go through `tenant_settings.py`'s validators and the `settings.features` flag model, and are listed in `TENANT_FEATURE_FLAGS_REFERENCE.md`. |
| **Local development and tests** | Inline modes (`NOTIFY_MODE=inline`) so the existing 47 test files and DynamoDB-local work unchanged; contract tests for each queue message shape. |
| **Deployment** | Today: `./build_lambda.sh` by hand, test then prod behind an approval prompt, CI/CD postponed. Each new function multiplies that. Decide the build layout (a script per function, or one script with a function list) before building the second one, and treat CI/CD as a prerequisite of function number three (05). |
| **Cold start and size** | Small functions (worker, scheduler) import less than the core; measured Quart import cost is about 340 ms once per cold container (`FUTURE_RELEASES.md`). A worker that does not import Quart is faster to start. |
| **Cost** | More functions: more log groups, queues, alarms and an EventBridge rule per cadence. Expected to be small next to DynamoDB and SES at the current scale; not estimated. |

## 8. What the core looks like after

Not smaller by much in lines on day one (the code moves out over time), but with these properties:

- No email, report, export or job code on the checkout path or sharing its memory.
- An explicit list of what it owns (the "Not moving" list in 03) and everything else treated as a client of it.
- One writer to commerce state, with a service credential as the only route for other writers.
- Documented route entries: 237 today; 211 after the 26 routes move (209 if the audit reads also move); 160 after the 51 duplicate verbs are also retired (158 with the audit reads moved).
