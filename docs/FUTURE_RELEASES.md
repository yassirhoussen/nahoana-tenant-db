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

**What the code does today.** `POST /api/platform/setup-db` only creates missing tables (`_ensure_table` in `src/utils/db_setup.py`): a table that already exists is skipped, so **a GSI added to a model is not added to an existing table**. Queries on it would fail on prod until the index exists. That is the gap to close before the first such change.

**Points the plan must cover** (to decide when the need appears):
1. **Mechanism:** a DynamoDB `UpdateTable` that adds the index (one GSI per call, the table stays available; the index backfills on its own in the background and can take a long time on a big table). Run it from a script or a migration step, never from a request handler, and check the index is `ACTIVE` before any code that queries it is deployed.
2. **Order:** create the index first, deploy the code that uses it second, so the old code keeps working. Rolling back means deploying the old code; the index can stay.
3. **Cost and limits:** an index doubles the write cost of the attributes it projects; DynamoDB allows 20 GSIs per table; project only what the query needs.
4. **Tenants with no value:** a record that lacks the new key attribute is simply absent from the index. A backfill (set the attribute on old rows, per tenant, resumable) is only needed if old rows must appear in it. That backfill is where the migration runner earns its place.
5. **Tenant isolation:** the new index's partition key must keep `tenant_id` in it (or the query must filter on it), like the existing indexes, so one tenant can never read another's rows through it.
6. **Test first:** apply to the `nh_test_*` tables, run the isolation suite and `tests/test_tenant_isolation.py` against it, then prod.
7. **Setup script:** extend `setup-db` (or add `scripts/add_gsi.py`) so an index declared on a model but missing from an existing table is reported, and created on request. Today it is not even reported.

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
