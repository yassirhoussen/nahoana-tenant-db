# Phase 4B: Audit log

| | |
|---|---|
| Status | **Built and tested offline (2026-12-09), not deployed.** Events for every write were wired in the handler pass (done 2026-12-14, `AUDIT_COVERAGE_REQUEST.md`; the client merge event is the one exception) |
| Scope | [Roadmap, Phase 4B](../MULTI_TENANCY_ROADMAP.md#phase-4b-audit-log) |
| Previous / next | [Phase 4](PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md) / [Phase 5](PHASE_05_LOCALIZATION.md) |
| Requested by | `nahoana-tenant-admin/docs/AUDIT_LOG_BACKEND_REQUEST.md` (events, record shape, endpoints, acceptance) |

Numbered 4B so that phases 5-10 keep their numbers.

## Questions and answers

| # | Date | Question | Answer (owner) |
|---|---|---|---|
| 4B.1 | 2026-12-09 | Same transaction as the action, everywhere, or only for sign-in, users and money? | **Same transaction, in a separate table** associated with `tenant_id`, `user_id`, the request and the payload. |
| 4B.2 | 2026-12-09 | Is the audit log part of Phase 4? | **No: its own phase.** |
| 4B.3 | 2026-12-09 | Visibility and requests (`nahoana-tenant-admin`'s Q14) | SUPER_ADMIN (Nahoana) only; a tenant gets its log on request, at most 30 days per request; `nahoana-tenant-db` writes the records itself. |

## Open questions

Answered with proposed defaults and built (4B.D1-4B.D6); `nahoana-tenant-admin` may change any of them.

| # | Question | Built answer |
|---|---|---|
| 4B.Q1 | Retention | 400 days (about 13 months), DynamoDB TTL on `ttl` (`AUDIT_RETENTION_DAYS`). |
| 4B.Q2 | Volume and payload | Every order-status advance is recorded, but only with `status` old -> new; `changes` holds only named fields, never a secret (fields named like password / otp / reset / token / secret / hash / code / key are refused by `audit.change()`). |
| 4B.Q3 | Unknown-tenant login attempts | Platform table `PlatformAuditEvents` (day + event_id), read with the platform key at `GET /api/platform/audit/events`. |
| 4B.Q4 | Tenant requests for a period | Outside the product (email or ticket); no request endpoints. A SUPER_ADMIN exports the CSV. |
| 4B.Q5 | Same-transaction write | `audit.op(event)` is a `transact_write` op: the action's own write(s) and the record commit together (`BaseDAO.save_with(obj, *ops)`, `_write` in `user_logic`, `PaymentDAO.save_with_claim(payment, *ops)`). Refusals and events with no state change are written on their own (`audit.record` / `record_quietly`). |

## Prerequisites

- Phase 4 (sessions, users, request IDs).

## Decisions made while building

| # | Date | Decision |
|---|---|---|
| 4B.D1 | 2026-12-09 | **Tables.** `AuditEvents` (tenant table: `tenant_id` + `event_id`) and `PlatformAuditEvents` (platform: `day` + `event_id`), both with a `ttl`. `event_id` = UTC timestamp to the microsecond + random suffix, so ids sort by time and a window is a key range (`query_key_range()` in `dynamodb_service.py`), not a scan. Typed `AuditChange(field, old, new)`, no opaque dicts. Read only through `AuditLog` / `PlatformAuditLog` (`src/dao/audit_log_dao.py`), which are deliberately not `BaseDAO`s: no save, update or delete exists. TTL enabling moved into `BaseModel.create_table` for any model with `ttl_attribute`. |
| 4B.D2 | 2026-12-09 | **Fail closed on actions, quiet on refusals.** An action and its record are one transaction, so an action can't succeed without its record. A refused login keeps its generic answer even if the audit write fails (logged `[audit_write_failed]` at critical level). Reading or exporting the log writes its own record first; if that fails, nothing is returned. |
| 4B.D3 | 2026-12-09 | **Unknown usernames.** A typed username is stored only if it looks like a username (3-64 of letters, digits, `.`, `_`, `-`); otherwise only `sha256:<12 hex> (len N)`, since it may be a password. A known workspace gets a tenant event with `attempted_username` / `attempted_workspace`; an unknown or suspended one a platform event. |
| 4B.D4 | 2026-12-09 | **Who reads.** `GET /api/audit/events` and `/events/export` need a signed-in SUPER_ADMIN session (route table + a check in the handler, so a tenant admin key, which has no user, gets `403`). `from` and `to` are required and at most 30 days apart (`400 WINDOW_TOO_LARGE`). Newest first, cursor pagination; a filtered page is filled by reading on. Export is CSV, capped at 50,000 rows (`413`), typed text neutralised against spreadsheet formulas. |
| 4B.D5 | 2026-12-09 | **Wired now:** login success and failure (wrong password, unknown user, locked, inactive, unknown workspace), account locked, OTP sent / failed / passed, logout, forgot / reset / change password, user created / updated / role / status / MFA / deleted, account unlocked, sessions revoked, payment added (inside the payment + claim transaction), audit read and export. SUPER_ADMIN actors are flagged `platform_staff`. |
| 4B.D6 | 2026-12-09 | **Not wired yet, flagged in `HANDLER_UPDATE_BACKLOG.md`:** refund, store credit issued / redeemed, invoice status changed and reconciled, order canceled / status advanced / edited, partial-payment setting changed (all in handlers that save several records one by one; they get the unit of work of the handler pass), tenant settings changed / suspended / reactivated (operator scripts today, Phase 7 platform API), session expired by the 4-hour cap, forced password reset (no such feature). |


## Resolution

Built 2026-12-09 and tested offline (`tests/test_staff_auth.py::check_audit_log`, `tests/test_payment_integrity.py`). Not deployed: run `setup-db` (creates `AuditEvents` and `PlatformAuditEvents`; TTL is enabled best-effort), then check TTL on real AWS. The events listed in 4B.D6 are wired in the handler pass; until then the log is incomplete for orders, refunds, credit and tenant changes, and `nahoana-tenant-admin` should not present it as complete.

## Verification

| Date | Check | Result |
|---|---|---|
| 2026-12-09 | `tests/test_staff_auth.py::check_audit_log` (moto): SUPER_ADMIN login flagged `platform_staff`; failures by reason, lock event, typed password never stored, unknown workspace in the platform log; role / delete / unlock / revoke / logout / forgot / change events with actor and changes; reading is audited; MANAGER, ADMIN, tenant key refused; 31-day window refused; no write route; newest first, paging with a filter, CSV export audited, no secret in any record; another tenant's SUPER_ADMIN sees only its own events | Pass |
| 2026-12-09 | `tests/test_payment_integrity.py`: the `payment_added` record rides in the claim transaction | Pass |

Not verified on real AWS: TTL on the two tables, the transactions with an audit put, key-range queries at volume. Exit criteria: see the roadmap and `nahoana-tenant-admin`'s request doc.
