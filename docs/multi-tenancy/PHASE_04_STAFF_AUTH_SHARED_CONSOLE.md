# Phase 4: Staff auth for the shared admin console

| | |
|---|---|
| Status | **In progress** (step 4.1 done 2026-12-09) |
| Scope | [Roadmap, Phase 4](../MULTI_TENANCY_ROADMAP.md#phase-4-staff-auth-for-the-shared-admin-console) |
| Previous / next | [Phase 3](PHASE_03_PROVISIONING_AND_TEST_ENV.md) / [Phase 5](PHASE_05_LOCALIZATION.md) |

## Questions and answers

| # | Date | Question | Answer (owner) |
|---|---|---|---|
| 4.1 | 2026-12-07 | How will tenant staff use the admin side? | **One shared admin console for all tenants.** Staff log in to a tenant and get a tenant-scoped staff session; roles are enforced by `nahoana-tenant-db`. |
| 4.2 | 2026-12-07 | (Was 4.Q1, via 2.Q8) How does a staff member choose their tenant at login? | **A slug in the route, on one given domain or sub-domain** shared by all tenants: `https://<console host>/t/<slug>/…`. No per-tenant subdomains (no per-tenant DNS or console routing). The login takes the slug from the route, plus email and password. |
| 4.3 | 2026-12-07 | (Was 4.Q4, via 2.Q8) Which repo builds the shared admin console, and when? | **`nahoana-tenant-admin`, once all `nahoana-tenant-db` (`nahoana-tenant-db`) work is finalized.** Not in parallel with `nahoana-tenant-db` phases. Note: `nahoana-tenant-admin`'s settings request says "now"; this answer supersedes it. |
| 4.4 | 2026-12-08 | Who decides session lifetime, OTP policy, roles and what each role can see and do? | **`nahoana-tenant-admin`**: these are its product and policy decisions. `nahoana-tenant-db` implements what it specifies; it still always takes the tenant from the staff session. Questions sent as `nahoana-tenant-admin/docs/STAFF_AUTH_MULTI_TENANT_REQUEST.md` (Q1–Q15). |
| 4.5 | 2026-12-09 | Sessions, OTP, revocation (was 4.Q2, 4.Q3) | Per `nahoana-tenant-admin`'s reply (Q1-Q3): 30-minute token, refreshed when within 10 minutes of expiry, 4-hour absolute cap, 25-minute client-side idle logout. OTP when `mfa` is not `none`; always for SUPER_ADMIN (email fallback); no remember-device. Disable, role change, password reset and MFA change end all sessions; logout calls `nahoana-tenant-db`; ADMIN/SUPER_ADMIN can force-logout a user of equal or lower rank. Per-tenant session settings and self "log out everywhere": later. |
| 4.6 | 2026-12-09 | Accounts and roles (was 4.Q3, 4.Q5 in part) | Login by `username` + `tenant_slug`; username and email each unique within a tenant (`nahoana-tenant-admin`'s request doc was updated for email uniqueness; `nahoana-tenant-db` enforces it). One account per tenant. SUPER_ADMIN is Nahoana-only; ADMIN is the tenant's top role and manages its users; MANAGER and ADMIN are separate tiers again. Guards (all backend-enforced): no granting above own role, no acting on a user ranked above oneself, no changing own role or status, a tenant keeps at least one active ADMIN, only SUPER_ADMIN touches SUPER_ADMIN accounts. Nahoana staff access = a SUPER_ADMIN account created inside the tenant by a Nahoana SUPER_ADMIN, read-only for the tenant's ADMINs. |
| 4.7 | 2026-12-09 | Token model and caching | **Opaque bearer token, stored hashed, revalidated on every call** (`Authorization: Bearer` next to `nahoana-tenant-admin` key); tenant and role from `nahoana-tenant-db`'s own records. **Session and user reads stay uncached** (owner), so a role change or disable applies on the next call. |
| 4.8 | 2026-12-09 | Who defines the route → role table? | **The admin console defines which routes each role may access; `nahoana-tenant-db` enforces it.** `nahoana-tenant-db` publishes its route list for `nahoana-tenant-admin` to assign. Role management in more detail, and extending a role with permissions on specific records (view or edit certain records), are drafted later and left for implementation (4.Q6). |
| 4.9 | 2026-12-09 | Trust `X-Client-IP`? | **Yes**, trusted from `nahoana-tenant-admin`-key holder (`nahoana-tenant-admin` key is the credential). It feeds the per-IP login limit and audit records. `X-Request-Id` likewise. |
| 4.10 | 2026-12-09 | Error shape | **The unified response shape** (`{message, data}`) plus `error_code`, replacing the auth hook's `{"error": …}` (TODO.md: one response structure for every endpoint). |
| 4.11 | 2026-12-09 | Audit log | **Its own phase, 4B.** Written in the same transaction as the action, into a separate table associated with `tenant_id`, `user_id`, the request and the payload (owner). Numbered 4B so phases 5-10 keep their numbers. |
| 4.12 | 2026-12-09 | First users of a tenant | **An operator script** creates the first ADMIN and any Nahoana SUPER_ADMIN (owner: yes). |
| 4.13 | 2026-12-09 | Login limits | Backend-enforced: per tenant and username, 5 failures in 15 minutes lock the account for 15 minutes; coarser per-IP limit across tenants; same limits on OTP and password routes; lock status fields on the user record; ADMIN unlock. Failures also go in the audit log (4B). |
| 4.14 | 2026-12-09 | Who owns 4.Q6-4.Q9? | **`nahoana-tenant-db` owns all four**; `nahoana-tenant-admin` supplies the permission names and the role assignments and reviews the result. Proposed by Claude, adopted when the owner approved the plan and asked to start. |
| 4.15 | 2026-12-09 | Where does the route -> role table live? (was 4.Q7) | **In `nahoana-tenant-db` as a code file** deployed with the routes; `nahoana-tenant-admin` proposes its content against the published route list. A route with no entry is refused, and a test fails if a route has none. Not a runtime file published by the console, not a tenant setting. |
| 4.16 | 2026-12-09 | Tenant status on staff calls (was 4.Q8) | **Read uncached on every staff call** (one extra read); storefront and API-key traffic keep the 60-second tenant cache. |
| 4.17 | 2026-12-09 | Unify responses now, or only the auth path? (was 4.Q9) | **Every endpoint, now**, as step 4.1: no console is built against today's shapes yet. Done (see 4.D3). |
| 4.18 | 2026-12-09 | Design points settled in review | Sessions live in a **platform table** keyed by token hash (the tenant is unknown when the token arrives; a second index lists a user's sessions for revocation; a DynamoDB expiry attribute cleans up; challenge tokens share it with a short life and an attempt counter). **Unique usernames and emails use claim rows** written in the same transaction as the user (the `PaymentClaims` pattern). Route access is checked in `check_api_key()` from the route table, plus handler-level checks (VIEWER status advance, rank guards, money fields, bulk user operations, last ADMIN). Lockout counters use atomic updates; per-user counts on the user record, per-IP counters in a platform table. Tenant admin keys keep working for scripts and bypass the role table. |
| 4.19 | 2026-12-09 | OTP and reset codes at rest | **Hashed** (owner: agreed). Done in step 4.1. |
| 4.20 | 2026-12-09 | Ship the user-route fixes first? | **Yes**, before the rest of Phase 4 (owner). Done as step 4.1. |
| 4.21 | 2026-12-09 | Scope of username and email uniqueness | **Within a tenant (slug + email, slug + username)**: no two users of one tenant share either; enforced in the database with claim rows written in the same transaction as the user (4.18), not by checking first (owner). Another tenant may reuse the same values. Proposed, awaiting confirmation: email trimmed and lowercased on write and lookup; username uniqueness and login case-insensitive (stored as typed); a deleted account keeps its claims (reactivation only); changing an email or username moves its claim in the same transaction; error codes `EMAIL_TAKEN`, `USERNAME_TAKEN`. |
| 4.22 | 2026-12-09 | Telling `nahoana-tenant-admin` what it must have in place | Done: `nahoana-tenant-admin/docs/NAHOANA_TENANT_DB_REQUIREMENTS_FOR_ADMIN.md` (done vs planned items: response structure, field allowlists, slug, uniqueness, password rules, sessions, error codes, roles, lockout, tenant data, audit). Kept current at each Phase 4 step. |

## Open questions

Answer these before or during the phase, then move each one into the table above with its date. (4.Q2, 4.Q3 and 4.Q5 are closed by 4.5-4.8; 4.Q7-4.Q9 by 4.15-4.17.)

| # | Question |
|---|---|
| 4.Q6 | Role management in more detail, and **record-level permissions**: how a role is extended with specific permission to view or edit certain records, and how `nahoana-tenant-admin` handles it. Draft before implementation; implementation later. |
| 4.Q10 | (asked in the note above, section 5) Password rules (minimum length, complexity): none exist today (any non-empty password is accepted on reset and update). `nahoana-tenant-admin` to say what it wants; `nahoana-tenant-db` enforces it. |


## Prerequisites

- Phases 1 and 3.

## Decisions made while building

| # | Date | Decision |
|---|---|---|
| 4.D1 | 2026-12-09 | **Correction to the plan review:** username is *not* unique by key. The Users key is `tenant_id` + `user_id`; `username` and `email` are only indexes, and uniqueness was a read-then-write in the handlers (racy, and an index read can miss a record written a moment ago). Real uniqueness needs claim rows (4.18), planned with the sessions work. Step 4.1 added the in-request duplicate check for bulk creation only. |
| 4.D2 | 2026-12-09 | **Step 4.1, user routes** (`src/handlers/user_management.py`, rewritten). Found in the existing code and fixed: (1) the update routes copied every payload key onto the user (`PUT /<id>/status` with a role changed the role; a password hash or OTP could be set the same way), so each route now takes only its own fields and answers `400` for any other; (2) create read `user_id`, role, password hash, OTP and reset code from the payload and wrote unconditionally, so a request could replace an existing user: the ID is now always generated, only listed fields are read, and the write is conditional (`attribute_not_exists(user_id)`); (3) `UserRole.USER` does not exist, so create without a role and `revoke-admin` failed: the default is `VIEWER`; (4) `first_name` / `last_name` (the documented names) were never stored, since the model reads `firstname` / `lastname`: both spellings are mapped; (5) `forgot-password` answered 404 for an unknown email and returned the `user_id`: it now answers one generic `200`, and `reset-password` one generic `400`; (6) the login and reset payloads (passwords, reset codes) were written to the debug log: removed; (7) an unknown username skipped the password hash: a dummy hash is now checked so timing matches; (8) reactivating a deleted account failed unless the username changed; (9) `/mfa` without an `mfa` field was a server error; (10) bulk update accepted unvalidated values and any field. OTP and reset codes are stored hashed (4.19). |
| 4.D3 | 2026-12-09 | **Step 4.1, one response structure (4.17).** `error_response` now includes `"data": null`; the API-key hook, 401/403/404/500 handlers, `/`, `POST /api/platform/setup-db`, `items/create` (was `{"type", "message", "result"}`), `delivery/estimate`, the deprecated admin routes and every user route use `success_response` / `error_response`. Three missing `await`s in `discount_management.py` fixed (they returned a coroutine). `GET /api/health` keeps `{"status": "ok"}` (infrastructure probe). Dead `src/services/auth_service.py` and `session_service.py` deleted. `tests/test_response_shape.py` scans the source (no `jsonify` outside `response.py`, every helper call awaited) and checks the hook and error handlers at runtime. API_CONTRACT v7.7. |
| 4.D4 | 2026-12-09 | **Left for later steps, on purpose:** OTP attempt limits and the challenge token that replaces `resend-otp/<user_id>` and the bare `user_id` on verify-OTP (4.3: until verify-OTP issues a token there is nothing to steal, but the limits must exist before it does); `update-password` taking a `user_id` from the body (4.3: it will use the token's user); uniqueness claim rows (4.3); ending sessions on disable, role change, password reset and MFA change (4.3/4.4); rank guards and role checks (4.5). |

## Resolution

In progress. Step 4.1 (user-route fixes and one response structure) is done and tested; steps 4.2 to 4.7 are not started (the build order is in `WORK_STATE.md`).

## Verification

| Date | Check | Result |
|---|---|---|
| 2026-12-09 | `tests/test_user_routes.py` (moto): allowlists, generated IDs, conditional create, enum validation, reactivation, per-tenant isolation, bulk duplicates, no email enumeration, hashed single-use OTP and reset codes, payload never logged | Pass |
| 2026-12-09 | `tests/test_response_shape.py`: no raw `jsonify`, every response helper awaited, hook and error handlers answer `{message, data}` | Pass |
| 2026-12-09 | The seven earlier suites | Pass |

Exit criteria: see the roadmap (not yet met: steps 4.2 to 4.7).
