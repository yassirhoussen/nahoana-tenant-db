# Request: audit log API for the shared admin console

**Audience:** the `nahoana-tenant-db` backend team.
**From:** the owner of `nahoana-tenant-admin`.
**Drafted:** 2026-12-09.
**Status:** built (Phase 4B, see `docs/multi-tenancy/PHASE_04B_AUDIT_LOG.md`). Originally: waiting for the backend's review. Read together with
[`STAFF_AUTH_MULTI_TENANT_REQUEST.md`](./STAFF_AUTH_MULTI_TENANT_REQUEST.md)
(answers Q12, Q14 and Q15). No console code is requested yet.

## What the owner decided

- The audit log is **visible to SUPER_ADMIN only**. SUPER_ADMIN is a Nahoana-only
  role: tenants have none.
- A tenant gets its log **on request, for a given period, at most 30 days per
  request**.
- It has **its own backend API**, separate from the order, user and payment routes.
- **The backend writes the records.** The console is not trusted to report what
  happened: anything that reaches the backend is recorded, including calls from
  a bypassed or second Lambda.
- Failed logins, lockouts and unlocks are in the log (answer Q15).

## 1. What gets recorded

One record per event. The backend writes it in the same operation as the action
itself, so an action can't succeed without its record.

| Group | Events |
|---|---|
| Authentication | login success; login failure (wrong password, unknown user, inactive user, tenant suspended); OTP sent, OTP failed, OTP passed; account locked; account unlocked; logout; session revoked; session expired by the 4-hour cap |
| Passwords | forgot-password requested; password reset; password changed; forced password reset |
| Users | user created; role changed; status changed; MFA setting changed; sessions revoked by another user; user deleted |
| Money | payment added; refund (gateway or manual); store credit issued; store credit redeemed; invoice status changed; invoice reconcile |
| Orders | order cancelled; order status advanced; order edited after creation; partial-payment setting changed |
| Access | a SUPER_ADMIN session (Nahoana staff) acted in the tenant, so any action by a SUPER_ADMIN is flagged `platform_staff: true`; audit log read; audit export produced |
| Tenant | tenant settings changed; tenant suspended or reactivated |

Failed logins for an **unknown username** are recorded too, with the attempted
username text, so guessing can be seen. Never record a password, an OTP, a
reset code, an access token or a gateway secret, in any field.

## 2. Record shape

| Field | Notes |
|---|---|
| `event_id` | unique, sortable by time |
| `tenant_id` | from the session or, for unauthenticated events, from the slug in the login request |
| `occurred_at` | server time, UTC |
| `event_type` | from a fixed list (section 1) |
| `outcome` | `success` or `failure`, with `failure_reason` as a short code |
| `actor_user_id`, `actor_username`, `actor_role` | the acting user; empty for unauthenticated events |
| `platform_staff` | true when the actor is a SUPER_ADMIN |
| `target_type`, `target_id` | for example `user` + a user id, `order` + an order id |
| `changes` | for edits: field names with old and new values, excluding anything in the never-record list above |
| `client_ip`, `user_agent`, `request_id` | from the console's `X-Client-IP` and `X-Request-Id` headers; hints only |

Records are **append-only**. No update or delete route exists, not even for
SUPER_ADMIN.

## 3. Endpoints

All are tenant-scoped by the session, never by a URL or body field, like every
other route. All need the console key **and** a valid access token.

**`GET /api/audit/events`** (SUPER_ADMIN only)
- Query: `from`, `to` (required), optional `event_type`, `actor_user_id`,
  `target_id`, `outcome`, `platform_staff`, plus cursor pagination like the
  other list routes.
- **`to - from` may not exceed 30 days.** A longer window gets `400` with
  `error_code: WINDOW_TOO_LARGE`.
- Newest first.
- Reading the log is itself an audit event.

**`GET /api/audit/events/export`** (SUPER_ADMIN only)
- Same filters and the same 30-day limit. Returns the whole window as a CSV
  file, for handing to a tenant.
- Producing an export is an audit event.

**Tenant request for a period (optional, please confirm)**
- Q14 says a tenant asks for its log. The simplest reading is that this happens
  outside the product (an email or ticket to Nahoana) and a SUPER_ADMIN then
  uses the two endpoints above. If you would rather track the request:
  - `POST /api/audit/requests` (ADMIN, own tenant): `{ from, to, reason }`,
    30-day limit, creates a pending request and notifies Nahoana.
  - `GET /api/audit/requests` (ADMIN sees own tenant's; SUPER_ADMIN sees all).
  - fulfilling it means a SUPER_ADMIN produces the export above and marks the
    request done.
- The tenant ADMIN never receives event data through the API, only the
  request status. Delivery of the file is outside the API.

## 4. What the console will do

- Forward `X-Request-Id` and `X-Client-IP` on every call.
- Not write to the log. The console only reads it, and only in Phase 6, with a
  SUPER_ADMIN-only screen. Until then Nahoana staff call the API directly.
- Show **last login, last failed login, failed-attempt count and lock status**
  on the user page. Those fields live on the user record (Q15), not in the log,
  so they need no audit endpoint.

## 5. Questions for the backend

1. **Retention.** How long are records kept? A tenant may ask about an incident
   months later, so the owner suggests at least 13 months. Please confirm what
   storage allows.
2. **Volume.** One record per login attempt and per write is a lot of rows for
   a busy tenant. Please say what the storage cost looks like, and whether the
   order-status-advance events (the most frequent) should be recorded in full.
3. **Tenant requests.** Keep it outside the product, or build the request
   endpoints in section 3?
4. **Unknown-tenant login attempts.** They have no tenant to scope to. Should
   they go in a platform-level log that only SUPER_ADMIN reads?

## Acceptance

- Every event in section 1 produces a record, written by the backend, with no
  secrets in any field.
- A caller that is not SUPER_ADMIN gets `403` on every `/api/audit/*` read.
- A window over 30 days is refused.
- A call that bypasses the console (direct to the backend with a valid key and
  token) still produces records.
- There is no route that edits or deletes a record.
