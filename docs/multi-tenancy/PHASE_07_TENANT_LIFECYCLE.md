# Phase 7: Tenant lifecycle

| | |
|---|---|
| Status | **Built and tested offline 2026-12-14**: platform API (list, get, suspend, reactivate, issue and revoke keys), caller recording, 90-day key rotation flag, offboarding (export to the private bucket, 90-day retention, deletion), verified operators and entering a tenant (7.D13). Not built: service-account operators, `pending` tenant state, point-in-time recovery on table creation, single-tenant restore procedure, migration runner, create/settings through the API. Not deployed; the bucket policy is a file, not applied. |
| Scope | [Roadmap, Phase 7](../MULTI_TENANCY_ROADMAP.md#phase-7-tenant-lifecycle) |
| Previous / next | [Phase 6](PHASE_06_OBSERVABILITY_AND_LIMITS.md) / [Phase 8](PHASE_08_USAGE_METERING.md) |

## Questions and answers

| # | Date | Question | Answer (owner) |
|---|---|---|---|
| 7.1 | 2026-12-07 | Is tenant lifecycle (suspend, offboard, export, delete) in the roadmap? | **Yes.** |
| 7.2 | 2026-12-14 | 7.Q1: retention between offboarding and deleting a tenant's records? | **90 days.** |
| 7.3 | 2026-12-14 | 7.Q2: export format and destination? | **A private S3 bucket: `arn:aws:s3:::nahona-db-tenant-offboarding`** (sic: `nahona`). The prod function must be added to the bucket policy so it can write the export. |
| 7.4 | 2026-12-14 | 7.Q3: key rotation window? | **90 days**, to be validated by the front end and the admin console (the consumers of the keys). |
| 7.6 | 2026-12-14 | Should `X-Platform-Operator` be mandatory whenever the platform key is used? | **Yes**, for every call. Done (7.D7). The owner also asked whether a super-admin login with a bearer token should be required: see 7.Q8. |
| 7.5 | 2026-12-14 | 7.Q4: who may call the platform API? | One platform key stays, and **every audit record must also record the caller** (who made the call). |

## Open questions

| # | Question | Assumed in the build |
|---|---|---|
| 7.Q5 | Interpretation of 7.4 ("90 days rotation"): built as **a key is due for rotation after 90 days** (flag and filter, nothing is forced), with the old key working until it is revoked. If you meant the overlap between old and new key should be capped at 90 days, say so: it needs a per-key expiry that `check_api_key` enforces. | Rotation cadence 90 days; no automatic expiry. |
| 7.Q6 | The export contains everything the tenant stored, including password hashes. Who may read the bucket besides the two Lambda roles, and should the bucket keep versions or a lifecycle rule (for example expire exports after a year)? | Nobody else; no lifecycle rule applied (the policy file is a proposal). |
| 7.Q8 | Prove who the operator is. **Superseded by the design in [TENANT_LIFECYCLE_DESIGN.md](TENANT_LIFECYCLE_DESIGN.md)** (owner, 2026-12-14: Nahoana is a super-admin on every tenant; Option B there, a platform-level operator identity, answers this and the access question together). The first proposal was: **Proposal:** a platform call also needs `Authorization: Bearer <staff access token>` of a SUPER_ADMIN user of one designated operator tenant (config `PLATFORM_OPERATOR_TENANT_ID`), from the normal staff login (password and one-time code). The audit `operator` then comes from the verified user, not from the header; the header is dropped. The platform key stays as the second factor. Needs: which tenant holds the operators (a Nahoana-internal tenant), who creates the first operator, and how scripts and CI call the platform API (a service account, or keep the key-only path for them). | **Resolved (7.D13):** built as Option B. Operators are SUPER_ADMIN users of the operator tenant; the header survives only on `setup-db`. |
| 7.Q7 | The caller is recorded as the key kind plus the name in `X-Platform-Operator`, which is a claim of whoever holds the key. Named operators with their own credentials would make it proof. | **Resolved by 7.D13:** the operator is now verified (bearer of a SUPER_ADMIN of the operator tenant); the header only remains on `setup-db`. |

## Prerequisites

- Phase 3.

## Decisions made while building

| # | Decision | Why |
|---|---|---|
| 7.D1 | The platform API is a plain blueprint `platform_tenants` mounted at `/api/platform/tenants` (manifest and `NON_STAFF_ROUTES` updated). Only the platform key reaches it (`check_api_key`); tenant keys, the console key and staff sessions are refused with `403` before the handler runs. | Same pattern as `/api/platform/audit/events`: a tenant credential must never reach platform data. |
| 7.D2 | First part is get/list, suspend/reactivate and issue/revoke key. Create and settings edits stay with `scripts/provision_tenant.py` and `scripts/tenant_settings.py` for now. | The go-live gate needs suspend and rotation; create and edit already have safe, tested scripts. |
| 7.D3 | Suspend and reactivate are idempotent (`changed: false`, no second audit event). Each change is saved together with its audit event in one transaction, in the tenant's own audit log (`tenant_suspended`, `tenant_reactivated`, with the optional `reason`), so the tenant's SUPER_ADMIN can see it. | A repeated call must not write noise; the record of who/why is part of the change. |
| 7.D4 | A suspension stops staff sessions at once (staff calls read the tenant fresh) and API keys within the cache TTL (60 s) on other warm containers. | The cache is the shared platform TTL; shortening it for tenants only would cost a read per request. |
| 7.D5 | Issuing a key returns its plaintext once, in the `201` answer, and never again (only the hash is stored; `GET` shows `key_id`, scope, status, label, dates). Issuing and revoking write `tenant_key_issued` / `tenant_key_revoked` to the tenant's audit log (the `key_id`, never the key). | Same rule as the script. The platform's own logs mask `X-API-KEY`, but the response body is the caller's to protect. |
| 7.D6 | Revoking the last active key of a scope answers `409` unless `{"allow_last": true}` is sent; a `key_id` prefix of 8 or more characters must match exactly one key. | Same protection as `tenant_keys.py`: an operator must not cut a consumer off by accident. |
| 7.D7 | **Caller recorded on every audit record** (7.5). `AuditEvent` and `PlatformAuditEvent` gain `actor_kind` (what `Caller` says: `STAFF`, `TENANT_ADMIN_KEY`, `ECOM_KEY`, `PLATFORM_KEY`, `CONSOLE_PUBLIC`) and `operator` (platform-key calls: the `X-Platform-Operator` header, 2-100 characters), next to the client IP, user agent and request id (now the server's own request id). Every platform-key call must send `X-Platform-Operator` (`400 OPERATOR_REQUIRED` without it, nothing done; changes first, then every call from 2026-12-14 on owner decision 7.6, enforced in `check_api_key`). Platform **reads** (`GET /api/platform/tenants*`, `GET /api/platform/audit/events`) write a `platform_read` event to the platform audit log, with the operator when one was sent. Lifecycle changes are written to the tenant's own log and to the platform log (which outlives the tenant). `actor_kind` and `operator` are filters and CSV columns of the audit read. | The owner asked that audit calls be recorded by caller. A header is only a claim by the key holder, so 7.Q7. |
| 7.D8 | **Key rotation is 90 days** (`KEY_ROTATION_DAYS`, default 90): each key shows `age_days` and `rotation_due` (active and at least that old), a tenant lists `rotation_due` key ids, and `GET /api/platform/tenants?rotation_due=true` lists tenants that have one. Nothing is revoked or blocked automatically; the old key works until revoked. The consumer checklist below is what "validated by the front end and the admin console" means in practice. | The owner set 90 days and asked the consumers to validate; see 7.Q5. |
| 7.D9 | **Offboarding** (`POST .../offboard`): export first, then (only if the export succeeded) status `offboarding`, `offboarded_at`, `delete_after` = now + `OFFBOARDING_RETENTION_DAYS` (90), `export_location`. An offboarding tenant is inactive: its keys and staff sessions stop (same check as a suspension). `reactivate` cancels it. A failed export answers `502 EXPORT_FAILED` and changes nothing. `POST .../export` writes an export without stopping the tenant. | Owner answers 7.2 and 7.3. A tenant must never be stopped without a copy of its data. |
| 7.D10 | **Export layout:** `s3://<bucket>/tenants/<tenant_id>/<UTC timestamp>/` with one `<Table>.jsonl` per shared table (raw items of that tenant's partition, one JSON object per line), `_tenant.json` (the registry row and its keys by id, never a key hash) and `manifest.json` (per table: items, bytes, SHA-256; **written last**, so a prefix without it is incomplete). Objects are written with `ServerSideEncryption=AES256` (or `aws:kms` with `OFFBOARDING_KMS_KEY_ID`). The prefix carries a timestamp, so a second export never overwrites the first. | Easy to restore from and to verify; the explicit encryption header satisfies a bucket policy that denies unencrypted puts. |
| 7.D11 | **Deletion** (`POST .../delete`, `{"confirm": "<tenant_id>"}`): refused unless the tenant is `offboarding`, `delete_after` has passed (`409 RETENTION_NOT_REACHED`, with the date), and `manifest.json` is still in the bucket (`409 EXPORT_FAILED`: export again). It deletes only that tenant's partition in every shared table, its API keys and staff sessions, keeps the registry row (and the slug claim, so the name is not reused) with status `deleted` and the settings cleared (contact details are personal data), and records `tenant_deleted` in the platform log only (the tenant's own log is deleted with it). Nothing deletes automatically when the 90 days pass: an operator makes the call. | Irreversible, so explicit; the export check means "deleted" always has a copy. |
| 7.D12 | **Bucket policy and IAM are files, not applied by this repo:** `deploy/s3/offboarding-bucket-policy.json` (the prod and test Lambda roles may write and read `tenants/*`; TLS and encryption required) and `deploy/s3/lambda-offboarding-iam-policy.json` (the same on the roles). | Infrastructure changes are the owner's to apply. Procedure in `docs/PROD_GO_LIVE_CONFIGURATION.md`. |
| 7.D13 | **Operators and entering a tenant (Option B):** operator = SUPER_ADMIN user of the fixed operator tenant `nahoana` (a constant, not a setting; owner 2026-12-15), whose last active SUPER_ADMIN can't be disabled, deleted or demoted (`409 LAST_OPERATOR`); platform calls need the platform key and that user's bearer (`OPERATOR_FORBIDDEN` otherwise); `setup-db` keeps key + `X-Platform-Operator`. `POST .../enter` gives a synthetic SUPER_ADMIN session (user `platform:<entry>`, entry from `PLATFORM_SUPPORT_ENTRIES`), read-only on suspended/offboarding tenants, never on the operator tenant; disabling an operator or removing an entry ends those sessions. Deviation from the design doc: operators are ordinary users of the operator tenant, not a separate `PlatformOperators` table, so login, MFA, lockout and revocation are reused. Operator session timing stays the normal staff timing (owner 2026-12-15). Not built: service-account operators. | Reuses the staff login instead of a second credential system. How-to: `docs/HOWTO/HOWTO_PLATFORM_OPERATORS.md`. |

## Rotating a tenant's keys: what the front end and the admin console must confirm

Due after 90 days (`rotation_due`). Procedure: issue a new key of the same scope (`POST .../keys`), put it in the consumer's configuration, deploy and check its traffic works, then revoke the old one (`POST .../keys/<key_id>/revoke`). Both keys work until the revoke, so there is no downtime, and a leaked key is revoked at once without waiting for the 90 days.

Each consumer confirms, before the first production rotation (write the answer and date here):

| Consumer | Key | Confirm | Confirmed |
|---|---|---|---|
| `nahoana-core-front` (storefront) | `ecom` | The key comes from configuration (environment or secret), not from the code; replacing it needs a deploy or restart, not a rebuild; nothing caches the old key beyond that; it can be changed in under a day. | pending |
| Admin console (shared, `sw-admin-console`) | console key (platform-level), and a tenant `admin` key only where scripts use one | It uses staff sessions plus the console key, which is not a tenant key and is not rotated by this API; it holds no per-tenant `admin` key in code or in the browser. | pending |
| Scripts and integrations holding an `admin` key | `admin` | They read the key from configuration and are listed in the tenant's records of who holds one. | pending |

## Resolution

Built 2026-12-14:
- `src/handlers/platform_tenants.py`: list, get, suspend, reactivate, issue key, revoke key, export, offboard, delete (`/api/platform/tenants`).
- `src/business_logic/tenant_lifecycle.py`: `export_tenant`, `export_exists`, `delete_tenant_data`; `ExportFailedError` in `src/exceptions/tenant_exceptions.py`.
- `Tenant`: statuses `offboarding` and `deleted`, fields `offboarded_at`, `delete_after`, `export_location`, `deleted_at`.
- Audit: `actor_kind`, `operator` on both audit models (filters, CSV columns), `platform_operator()` and the caller fields in `src/utils/audit.py`, new event types (`tenant_key_issued`, `tenant_key_revoked`, `tenant_exported`, `tenant_offboarding`, `tenant_deleted`, `platform_read`), platform reads recorded.
- Config `LIFECYCLE` (`OFFBOARDING_BUCKET`, `OFFBOARDING_KMS_KEY_ID`, `OFFBOARDING_RETENTION_DAYS`, `KEY_ROTATION_DAYS`); error codes `OPERATOR_REQUIRED`, `RETENTION_NOT_REACHED`, `EXPORT_FAILED`, `TENANT_STATE`.
- `deploy/s3/` policy files; `API_CONTRACT.md` 7.24 and 7.25; `tests/test_platform_tenants.py`.

Left in this phase: point-in-time recovery enabled when tables are created, a single-tenant restore procedure (from an export), the migration runner, `--tenant` on existing scripts, create and settings edit through the API, a scheduled reminder when a tenant's retention ends.

## Verification

`tests/test_platform_tenants.py` (offline, moto incl. S3): only the platform key reaches the routes; list and get show keys by `key_id` and never a secret; suspend and reactivate (idempotent, one event per change, reason recorded); issuing and revoking keys (overlap, last-key protection, shown once); **caller:** a change without `X-Platform-Operator` (absent, too short, odd characters) is `400 OPERATOR_REQUIRED` and changes nothing, a change records `PLATFORM_KEY`, the operator and a request id in the tenant's log and the platform log, reads (with and without an operator) and platform audit reads write `platform_read`; **rotation:** a key 100 days old is flagged and filterable, a revoked one is not; **offboarding:** a missing bucket answers `502` and the tenant keeps running, `export` leaves it running, `offboard` writes one JSONL per table plus `_tenant.json` and `manifest.json` (counts, only that tenant's rows, `AES256`, no key hash), stops its keys while another tenant keeps working, repeats are no-ops, reactivating cancels it, deleting needs `confirm`, the `offboarding` status, the end of retention (`409` with the date) and the export still in the bucket; after deletion alpha's records and keys are gone, beta's untouched, the registry row stays `deleted` with its settings cleared, and `tenant_deleted` is in the platform log with the operator.
