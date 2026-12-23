# Production configuration for go-live

Everything that has to be set up or changed in AWS and in the environment before `nahoana-tenant-db` serves a
real tenant. Written for the person operating the production account (owner or platform operator).

State read from the prod function `nahoana-tenant-db` on **2026-12-14** (read-only, secrets never printed):
runtime `python3.15`, handler `quart_app.handler`, `x86_64`, 512 MB, 900 s; env `ENVIRONMENT=production`,
`TABLE_PREFIX=nh_`, `SES_SHARED_SENDER`, `X_API_KEY_PLATFORM`, `ORDER_LINK_TOKEN_SECRET`, `PAY_LINK_TOKEN_SECRET`
set; public function URL (`AuthType NONE`, an API key is still required); **no code deployed** (the 299-byte
console placeholder), **no reserved concurrency**, no log group yet. The test function `test-nahoana-tenant-db`
is fully set up and is the reference.

Where a row says **Needed**, go-live is blocked without it. **Decide** means an owner decision first.

## 0. Before anything: what is not built yet

The roadmap's go-live gate for an external tenant is Phases 1, 2, 3, 4 and 6, plus suspend and key rotation from
Phase 7 (`docs/MULTI_TENANCY_ROADMAP.md`, Phase 9). Phases 1 to 6 are built and tested. **Phase 7's first part (platform API to
suspend or reactivate a tenant and issue or revoke its keys, `/api/platform/tenants`) is built and tested offline
(2026-12-14), not deployed**: with it, the go-live gate's suspend and rotation items are met once deployed with
`X_API_KEY_PLATFORM` set. Offboarding export, verified operators and entering a tenant are built too (Phase 7). Not built, and not gating: the items in `docs/FUTURE_RELEASES.md` (point-in-time recovery automation, single-tenant restore, tenant key rotation, adding a GSI to live tables, the migration runner) and usage metering (Phase 8).

## 1. Lambda function

| Setting | Value | State | Notes |
|---|---|---|---|
| Runtime, handler, arch | `python3.15`, `quart_app.handler`, `x86_64` | done | The build targets exactly this (`build_lambda.sh`, Phase 3 record 3.D3). |
| Memory, timeout, ephemeral | 512 MB, 900 s, 512 MB | done | |
| Code | the current `main` build | **Needed** | `./build_lambda.sh --stage prod --func_name nahoana-tenant-db --env_action skip` asks for approval before touching prod. Then `GET <function URL>/api/health` answers `{"status": "ok"}`. |
| Reserved concurrency | **Decide** (test uses 2) | **Needed** | Prod has none, so it competes with Sweet Vanilla and everything else for the account's pool. Set a value sized for all tenants together: Lambda's own throttle (`429` with no `X-Request-Id`) is shared by every tenant, and the per-tenant limiter cannot prevent it (live test, Phase 6 record). The account's unreserved pool must keep at least 100. |
| Function URL | `AuthType NONE` | done | Intended: the API key is the authentication. No CORS needed (the API is called server to server). |
| Log format | `Text` | done | Keep `Text`: the app writes its own JSON lines (`JSON_LOGS`). With Lambda's `JSON` format they would be wrapped a second time. |
| Log retention | **Decide** (suggest 90 days) | **Needed** | The test log group is set to **1 day**, which is wrong for any real use. The prod log group appears on the first invocation; set retention right after: `aws logs put-retention-policy --log-group-name /aws/lambda/nahoana-tenant-db --retention-in-days 90`. The audit log keeps business history for 400 days, separately. |
| Tracing, layers, VPC | none | done | No VPC: DynamoDB and SES are reached over the public endpoints. |

## 2. Environment variables on the prod function

Set from the prod env file (`.env`, git-ignored): `./build_lambda.sh --build false --env_action push --stage prod`
(asks for approval; local values win, keys that exist only on Lambda are kept). Never set `AWS_ACCESS_KEY_ID`,
`AWS_SECRET_ACCESS_KEY` or `host`: the role provides credentials, and `host` would point DynamoDB at a local
endpoint.

### Required

| Variable | Prod value | State |
|---|---|---|
| `ENVIRONMENT` | `production` (without it the app runs as `development`: DynamoDB at `http://localhost:8000`, every request fails, and the `nh_`-only table guard is off) | done |
| `TABLE_PREFIX` | `nh_` (the app refuses to start in production with anything but `nh_` or `nh_test_`, so Sweet Vanilla's unprefixed tables are unreachable) | done |
| `X_API_KEY_PLATFORM` | 256 hex characters, different from test | done |
| `ORDER_LINK_TOKEN_SECRET` | 256 hex characters, different from test | done |
| `PAY_LINK_TOKEN_SECRET` | 256 hex characters, different from test | done |
| `SES_SHARED_SENDER` | a verified SES identity (see section 5), never Sweet Vanilla's sender | done |
| `X_API_KEY_CONSOLE` | 256 hex characters, different from test; the same value goes into the shared admin console's server-side config | **Needed** (missing: without it no staff can log in) |
| `ADMIN_URL` | the shared admin console's public URL, e.g. `https://admin.<domain>/`. It builds the set-password link in staff emails (`<ADMIN_URL>/t/<slug>/auth/reset-password?...`). The default is `http://localhost:4000/`, so every welcome email would carry a dead link. | **Needed** (missing) |
| `SHOP_CANONICAL_ORIGIN` | the shared storefront's origin, used for order-view links when a tenant has no `urls.shop`. Default `http://localhost:3000`. | **Needed** unless every tenant sets `urls.shop` |

Generate secrets with `openssl rand -hex 128`, store them in a password manager first, and never reuse a test
value (`docs/HOWTO/HOWTO_CREATE_TENANT.md`, "Keys to prepare in advance").

### Recommended

| Variable | Default | Set to |
|---|---|---|
| `GEOCODING_USER_AGENT` | `nahoana-tenant-db/1.0` | A User-Agent that identifies the platform and a contact address, as Nominatim's usage policy asks. One value for all tenants. |

### Optional, with the platform defaults (change only on purpose)

| Variable | Default | Controls |
|---|---|---|
| `LIMIT_ADMIN_REQUESTS_PER_MINUTE` / `LIMIT_ECOM_REQUESTS_PER_MINUTE` | 600 / 300 | The **defaults given to a new tenant** (owner to confirm, 6.Q1). The limit itself is stored in each tenant's `limits` settings, where it is read and edited; `0` = none. Set these in the environment of whoever runs `provision_all.py` (the prod `.env`), since that is where the defaults are copied from. |
| `LIMIT_EMAILS_PER_DAY` | 500 | Same: the default daily cap on customer and internal emails stored on a new tenant (staff sign-in emails are exempt). |
| `LIMIT_STAFF_EMAILS_PER_DAY` | 100 | The default daily cap on staff sign-in emails (one-time codes, reset codes, set-password links), counted apart from customer emails. |
| `LIMIT_GEOCODES_PER_DAY` | 2000 | The default daily address lookups per tenant. Nominatim allows 1 request/second for the whole platform; past the cap a tenant gets its default delivery fee, as when a lookup fails. |
| `OFFBOARDING_BUCKET` | `nahona-db-tenant-offboarding` | The private S3 bucket the offboarding export is written to (Phase 7, owner answer 7.Q2). Leave the default unless the bucket is renamed. |
| `OFFBOARDING_KMS_KEY_ID` | _(empty)_ | Empty = the bucket's default encryption (SSE-S3, already set on the bucket). A KMS key id or ARN makes every export object `aws:kms` (the role then also needs `kms:GenerateDataKey` and `kms:Decrypt` on that key). |
| `OFFBOARDING_RETENTION_DAYS` | 90 | Days between offboarding a tenant and the earliest day its records may be deleted (owner answer 7.Q1). |
| `KEY_ROTATION_DAYS` | 90 | A tenant API key at least this old is flagged `rotation_due` (owner answer 7.Q3); nothing is forced. |
| `PLATFORM_SUPPORT_ENTRIES` | one `nahoana-support` entry | JSON list of `{"id","name"}` support entries an operator can enter a tenant under. |
| `JSON_LOGS` | `true` | JSON log lines with `tenant_id`, `api_scope`, `request_id`. |
| `ECOM_ALLOWED_ROUTES` | built-in list | Platform default for what the storefront key may call; a tenant adds or removes routes in `api_access`. |
| `STAFF_SESSION_MINUTES` 30, `STAFF_ABSOLUTE_MAX_MINUTES` 240, `STAFF_LOGIN_MAX_FAILURES` 5, `STAFF_LOGIN_LOCK_MINUTES` 15, `STAFF_IP_LIMIT` 50, `STAFF_PASSWORD_MIN_LENGTH` 12, and the other `STAFF_*` | see `src/config/config.py` | Staff session lifetime, lockout, limits and password rules (Phase 4). |
| `AUDIT_RETENTION_DAYS` 400, `AUDIT_MAX_WINDOW_DAYS` 30, `AUDIT_EXPORT_MAX_ROWS` 50000 | | Audit log retention and reads. |
| `CACHE_TTL_SECONDS` 60, `CACHE_MAX_ENTRIES` 5000, `CACHE_MAX_ENTRIES_PER_OWNER` 1000, `CACHE_VERSION_STAMP` false | | Read cache. Longer per-tenant TTLs need the tenant's recorded acceptance. |
| `MAX_PAY_LINK_TTL_SECONDS` 30 days, `MAX_ORDER_LINK_TTL_SECONDS` 7 days, `MAX_PAGE_SIZE` 100, `DEFAULT_PAGE_SIZE` 20, `BULK_MAX_ENTRIES` 200 | | Link lifetimes, pagination, bulk size. |

Unused (leave unset): `SES_ARN_TOPIC`, `STATIC_BUCKET_NANE`, `STATIC_BUCKET_PATH`, `REGION` (the region is
`ca-central-1`; set `REGION` only if that ever changes).

## 3. IAM

| Item | Action | State |
|---|---|---|
| Execution role `nahoana-tenant-db-role-xxvqsb23`, inline policy | `deploy/iam/prod-role-policy.json`: DynamoDB on `nh_*` (explicit **deny** on `nh_test_*`), `GetItem PutItem DeleteItem Query Scan BatchGetItem DescribeTable CreateTable UpdateTable UpdateItem UpdateTimeToLive DescribeTimeToLive`, and `ses:SendEmail` as `SES_SHARED_SENDER` only. Re-apply it after any change to the template. | matches as of 2026-12-08; **re-verify** it still includes `UpdateItem`, `UpdateTimeToLive`, `DescribeTimeToLive` (added in Phase 4) |
| Offboarding bucket `nahona-db-tenant-offboarding` (exists, `ca-central-1`; default encryption SSE-S3 and public access blocked already set; **no bucket policy yet**; versioning off) | An account admin applies the bucket policy that lets the prod and test Lambda roles write and read `tenants/*` and requires TLS and encryption: `aws s3api put-bucket-policy --bucket nahona-db-tenant-offboarding --policy file://deploy/s3/offboarding-bucket-policy.json`. The two role ARNs in the file are the ones currently on the functions (`nahoana-tenant-db-role-xxvqsb23`, `test-nahoana-tenant-db-role-j1hysuhf`); re-check them before applying. Same account, so the bucket policy alone is enough, but also add `deploy/s3/lambda-offboarding-iam-policy.json` to the prod role's policy so it works if the bucket policy is ever replaced. Decide: bucket versioning, and a lifecycle rule for old exports (none proposed). The exports hold password hashes: nobody but platform operators should be able to read the bucket. | **Needed** for offboarding (not for go-live) |
| A tenant with its own sender | add that identity's ARN to the SES statement of the role (and of test's role if tested there) | per tenant |
| Operator access for the scripts | a prod equivalent of `deploy/iam/operator-test-policy.json` for `nh_*` tables only (no `CreateTable`; tables come from `setup-db`), attached to the IAM user who runs `provision_all.py`, `tenant_keys.py`, `tenant_settings.py`. Does not exist yet. | **Needed** at provisioning time; remove or narrow afterwards |
| Alarms and metrics | whoever applies `deploy/cloudwatch/alarms.yaml` needs CloudFormation and CloudWatch rights (the app itself needs none: metrics are log lines) | **Needed** for alarms |

Applying inline policies needs `iam:PutRolePolicy`, which the local operator user does not have: an account admin
applies them (`deploy/iam/README.md`).

## 4. DynamoDB

- **Create the tables once**: `POST <function URL>/api/platform/setup-db` with `X-API-KEY: <X_API_KEY_PLATFORM>` and `X-Platform-Operator: <your name>`.
  About 80 seconds, so give the client a long timeout. Idempotent. Creates 21 tables under `nh_`, billing mode
  `PAY_PER_REQUEST` (on demand, so no capacity to size, but it shares the account's on-demand limits with Sweet
  Vanilla), and enables TTL on `StaffSessions`, `AuthAttempts`, `AuditEvents`, `PlatformAuditEvents`. Verify TTL
  afterwards (`describe-time-to-live` per table); the operator user could not read it on test.
- **Point-in-time recovery**: not enabled by `setup-db`. Turn it on for every `nh_*` table before real data exists
  (`aws dynamodb update-continuous-backups --table-name <t> --point-in-time-recovery-specification PointInTimeRecoveryEnabled=true`).
  **Needed.** Phase 7 is meant to automate this; until then it is manual.
- **Deletion protection**: recommended on every `nh_*` table (`update-table --deletion-protection-enabled`).
- **Indexes added after the first release** (branch `perf/dynamodb-reads`, 2026-12-22): a table created by a newer `setup-db` has them; a table that already exists needs `python3 scripts/add_gsi.py --env-file <file> --model Order --index CreatedAtIndex` and `--model Invoice --index ClientIdIndex` (once per environment, before or after the deploy: the code falls back to a filtered read and logs `[missing_index]` until they are ACTIVE). Orders also use `StatusIndex`, `ClientIdIndex`, `DeliveryDateIndex`, which already exist.
- **`ANALYTICS_CACHE_TTL_SECONDS`** defaults to 900 (reports are at most 15 minutes old); set `0` for fresh figures.
- Nothing to do for Sweet Vanilla's tables: they are unprefixed and unreachable from this backend (the prefix guard
  and the role's `nh_*` resource scope).
- Existing users: none on prod, so **do not run** `scripts/backfill_user_claims.py` (it is only for environments that
  had users before Phase 4).

## 5. SES

| Item | Needed | State |
|---|---|---|
| `SES_SHARED_SENDER` is a verified identity in `ca-central-1` (domain with DKIM and SPF, or at least the address) | yes | set; confirm it is verified |
| Account is **out of the SES sandbox** (production access). In the sandbox SES delivers only to verified addresses, so customer emails and staff OTPs fail. | yes | test account has production access (2026-12-08); confirm for the account used by prod, which is the same account |
| Daily sending quota is above the sum of the tenants' caps | yes | check `aws ses get-send-quota` |
| Bounce and complaint handling (SNS topic or event destination) | **Decide** | not built; a shared sender's reputation is shared by all tenants (the per-tenant daily cap limits damage, `limits.emails_per_day`) |
| A tenant's own sender | per tenant | verify the identity in SES, add its ARN to the role, then `scripts/tenant_settings.py --env-file .env --tenant <id> verify-sender` |

## 6. CloudWatch

1. Create an SNS topic for platform alerts and subscribe the people who should be paged (6.Q2, owner to decide who).
2. Apply `deploy/cloudwatch/alarms.yaml` with that topic: `TenantMismatch` (any occurrence, critical), 5xx rate
   over 5% for 5 minutes, 5 or more failed emails in 15 minutes, sustained `RateLimited`.
   `aws cloudformation deploy --stack-name nahoana-tenant-db-alarms --template-file deploy/cloudwatch/alarms.yaml --parameter-overrides AlarmTopicArn=<arn> --region ca-central-1`
3. Set log retention (section 1) and, optionally, a dashboard per tenant on the `Nahoana/TenantDb` metrics
   (`TenantId` dimension): `Requests`, `Errors`, `Latency`, `RateLimited`, `OrdersCreated`, `PaymentsCreated`,
   `EmailsSent`, `EmailsFailed`, `EmailsCapped`.
4. Run `tests/live_limits_check.py` style checks only against the test function; the live scripts refuse a
   `TABLE_PREFIX` other than `nh_test_` on purpose.

## 7. Provisioning the first tenant

With the prod env file (`--env-file .env`), after sections 1 to 5:

1. `python3 scripts/provision_all.py --env-file .env --tenants-file deploy/tenants/tenants.json ...` creates the
   tenant, its admin and storefront keys (record them: only the hash is stored) and its first staff users. It asks
   you to type the table prefix (`nh_`); keep that question for prod. Never reuse a test key.
2. Claim the tenant's slug (the console's workspace name): `provision_tenant.py --slug <slug>`, or part of
   `provision_all`. A slug is the same format as a tenant id and cannot be one of the reserved words (`platform`, `api`, `admin`, `t`, `www`, `public`).
3. Tenant settings, validated before saving: `scripts/tenant_settings.py --env-file .env --tenant <id> set --file <settings.json>`
   then `validate`. Required: `store.name`, `store.email`, the store address with latitude and longitude, and the tax
   (`tax.rate`, or `tax.components`). Check these for a real tenant:
   - `tax.regions` for every other province it ships to; `ships_internationally` only with
     `international_no_tax_confirmed` (Phase 5)
   - `locale`: `locales` (French and/or English), `currency`, `timezone`, `country`
   - `email`: its own `sender` if any, then `verify-sender`; `send_order_confirmation`, `send_order_update`
   - `urls.shop` when it has its own storefront
   - `delivery` pricing and `partial_payment`, `features`, `payments` (non-secret gateway settings)
   - `limits`: already stored by the provisioning script with the platform defaults (600 / 300 requests a minute, 500 emails a day); edit them in the tenant's settings only if they do not fit. `tenant_settings.py ... show` lists them, and `fill-defaults` fills a tenant that has none
   - `cache` TTLs above 60 s only with `--accept-cache-risk "<name>"`
   - gateway credentials (Helcim, Square) go in SSM Parameter Store, one SecureString per tenant and gateway, never in
     settings or env (Phase 2 answer 2.15); the role then needs `ssm:GetParameter` on that path if the storefront
     side does not hold them
4. Staff: each user gets a set-password email (needs `ADMIN_URL`, section 2, and SES, section 5); the first login
   uses email OTP when MFA is on. A SUPER_ADMIN is created for the master user `yha` when no user is listed.

## 8. The consumers

| Consumer | Change |
|---|---|
| Shared admin console (`nahoana-tenant-admin`) | base URL = the prod function URL; `X_API_KEY_CONSOLE` (same value as the Lambda); route table and role confirmations (Phase 4 follow-up (2)); reads `X-Tenant-Config-Version` and `GET /api/tenants/current` |
| Storefront (`nahoana-core-front`) | base URL; the tenant's **ecom** key; sends `X-Order-Token` / `X-Pay-Link-Token` as documented; can read `X-Request-Id` and must handle `429` with `Retry-After` |
| `API_CONTRACT_V2.md` | copy the current file (`V2-0.0.2`) to the consumer repos and follow `docs/CONSUMER_UPDATE_V2.md` (rule in `CLAUDE.md`); `API_CONTRACT.md` is frozen at 7.40, history only |
| Behaviour changes to confirm with both | unknown body fields are `400`; `item_id` rejected on item create; the ~45 placeholder stats routes are gone; cancel response shape; unknown catalogue item in a preorder is `422`; order and invoice summaries now carry `taxes[]` and `currency`; a delivery to an unlisted province is `422`; `429 RATE_LIMITED` per tenant |

## 8A. TODO before go-live: the operator tenant (`nahoana`) in AWS

**Status: not done in any AWS environment.** Without it no `/api/platform/*` call works (except `setup-db`): there is no operator to sign in as. Do it on test first, then prod, between sections 7 and 9 of the order below (it needs the tables and the SES identity first). The seven steps are in `docs/HOWTO/HOWTO_PLATFORM_OPERATORS.md`, section 8: push env vars, `setup-db`, edit the `nahoana` entry in `deploy/tenants/tenants.json` (placeholders), provision it with `provision_all.py`, set the first operator's password, create a second operator, check with the platform Postman collection. Needs the SES sender verified (the sign-in code is emailed).

- [ ] test environment
- [ ] prod environment

## 9. Order of operations on the day

1. Decide and record: reserved concurrency, log retention, alarm recipients, default limits, SES bounce handling.
2. Generate `X_API_KEY_CONSOLE`; fill the prod `.env` (section 2); push env (`--env_action push --stage prod`).
3. Re-apply the role policy if the template changed; create the operator policy for the provisioning user.
4. Deploy the code (`--stage prod`, approval prompt), set reserved concurrency and log retention.
5. `GET /api/health`; `POST /api/platform/setup-db` (long timeout); verify TTL; enable PITR and deletion protection.
6. Apply the alarm stack with the SNS topic.
7. Apply the offboarding bucket policy (section 3), and have the front end and the admin console confirm key rotation
   (checklist in `docs/multi-tenancy/PHASE_07_TENANT_LIFECYCLE.md`). Every platform call (including `setup-db`) needs `X-Platform-Operator: <name>`.
8. **Provision the operator tenant `nahoana` and its first two operators (section 8A, a TODO), before any other tenant**; then provision the tenant (section 7) and its settings; give the console and storefront their values (section 8).
9. Smoke test by hand: staff login with OTP, create and read a category, create an order and a payment on a test
   order, a pay-link and an order-view link, an order confirmation email, a `429` on a deliberately low limit, and
   one cross-tenant read that must `404`. Watch `TenantMismatch` stay at zero for two weeks (Phase 9 exit).

## 10. Rollback

- Code: redeploy the previous zip to the function (`aws lambda update-function-code`); settings and data are not
  touched by a code deploy.
- Env: `--env_action diff` shows what differs from `.env`; the previous values are in the password manager.
- Data: point-in-time recovery restores a table to a new table (section 4); the audit log records who changed what.
- A bad tenant setting: `tenant_settings.py ... set` again (it deep-merges and validates before writing); a tenant
  can be made inactive in the `Tenants` table to stop all its traffic at once (`401`, effective within the cache
  TTL, 60 s).
