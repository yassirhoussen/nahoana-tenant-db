# Open questions from `nahoana-tenant-db` for `nahoana-tenant-admin` (Phase 4)

**To:** whoever owns product and policy decisions in `nahoana-tenant-admin`.
**From:** `nahoana-tenant-db`, Phase 4 (staff auth), 2026-12-09.
**Context:** steps 4.1 to 4.7 are built and tested offline, not deployed. Read
[`NAHOANA_TENANT_DB_REQUIREMENTS_FOR_ADMIN.md`](./NAHOANA_TENANT_DB_REQUIREMENTS_FOR_ADMIN.md)
for what exists, and `nahoana-tenant-db/API_CONTRACT.md` v7.8, section 10, for exact shapes.
Each question below has a default that is **already built**. If you agree, answer "agreed";
if not, say what to change and `nahoana-tenant-db` will change it.

**Answered:** 2026-12-09 by `nahoana-tenant-admin`, in the "Answer" lines below. The "Contradiction to correct" section below asks for one change (password reset keyed by username), Q2 repeats it, and the section at the end adds five notes.

**How to answer:** fill the "Answer" line under each question (or reply in this file) and tell
`nahoana-tenant-db`. Numbers match `nahoana-tenant-db/docs/multi-tenancy/PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md`.

---

## Contradiction to correct: password reset is keyed by email in your build, and by username in the agreed design

**Action for `nahoana-tenant-db`:** please correct the items below and answer questions C1 to C12, in the code and in your documents, and tell
`nahoana-tenant-admin` when it is done. Until then the console can't build its forgot-password,
reset-password and set-password screens.

**What was agreed (owner decision, 2026-12-09).** `STAFF_AUTH_MULTI_TENANT_REQUEST.md`, Q4 and R1.1: the tenant
slug plus the username identify exactly one account, so password reset is keyed by **tenant slug plus username**.
Email is required, because the code is sent to it, but it does not have to be unique.

**What your documents and build say today.** `NAHOANA_TENANT_DB_REQUIREMENTS_FOR_ADMIN.md` and the contract
describe the older, email-keyed design:

| # | Where | Says today | Must say |
|---|---|---|---|
| 1 | Requirements doc 3.7, `POST /api/users/forgot-password` | `{tenant_slug, email}` | `{tenant_slug, username}`; same generic `200` always, code sent to the email stored on that account |
| 2 | Requirements doc 3.7, `POST /api/users/reset-password` | `{tenant_slug, email, reset_code, new_password}` | `{tenant_slug, username, reset_code, new_password}`; one generic `400` for any wrong code, username or workspace |
| 3 | Requirements doc 3.10, set-password link in the welcome email | `ADMIN_URL?email=...&reset_code=...&tenant=<slug>` | `<console host>/t/<slug>/auth/reset-password?username=<username>&reset_code=<code>` (tenant in the path, username not email) |
| 4 | Requirements doc 5, "No two users of one tenant share an email" | enforced in the database | not needed by the console; may be dropped (optional, can come later). If dropped, reactivating a deleted account must be keyed by username |
| 5 | Requirements doc 8, and `API_CONTRACT.md` "Lockout and limits" ("Forgot/reset-password: 5 per workspace + email per 15 minutes") | per workspace + email, 5 per 15 minutes | per workspace + username, 5 per 15 minutes |
| 6 | `API_CONTRACT.md` v7.8 changelog ("`/forgot-password` and `/reset-password` take `tenant_slug` (+ `email`)"), the `POST /forgot-password` and `POST /reset-password` sections, and the "Email and username are unique per tenant" line | email in the request bodies | username, as in rows 1 and 2 |
| 7 | The build of steps 4.1 to 4.7 (not deployed) | forgot and reset look the account up by email | look it up by slug plus username |
| 8 | Anything that counts or logs forgot/reset attempts per email (the contract's "per-email limits", the `AuthAttempts` table, and the audit events for forgot and reset) | keyed by email | keyed by username |

**What is unchanged.** Login stays `{tenant_slug, username, password}`. The logged-in change-password call
(`update-password`) already takes the user from the token and needs no change.

### Questions we need answered to build the username-keyed reset

Each has a proposed answer. If you agree, write "agreed"; if not, say what to change.

**C1. Users with no email.** The reset code is sent to the email on the account. Can a user exist today with
no email? *Proposed:* email stays required on create and update, and an existing account without one can't
use forgot-password (the generic `200`, nothing sent). Please say how many existing accounts that affects, if
any.

**C2. Unknown usernames must look like known ones.** Forgot-password for a username that doesn't exist, in a
workspace that doesn't exist, or for a disabled, deleted or locked account, must be indistinguishable from the
real case: same `200`, same body, and similar response time (no email sent only in the "fake" case, so send
the real one asynchronously or equalise the timing). *Proposed:* yes. Please confirm the build does this,
including the unknown-workspace case.

**C3. Rate limit for unknown usernames.** Forgot/reset is limited per workspace + username (5 per 15
minutes). Does the limit also count requests for usernames that don't exist? If it only counted real
accounts, hitting the limit would reveal that the account exists. *Proposed:* count every request, real or not,
in `AuthAttempts`, and keep the coarse per-IP limit as well.

**C4. Locked accounts.** A locked user (5 wrong passwords) is the most likely person to ask for a reset.
- Can a locked account request and use a reset code?
- Does a successful reset clear `failed_login_count` and `locked_until`?

*Proposed:* yes to both. A successful reset also ends every session, as built.

**C5. Disabled and deleted accounts.** Forgot-password for a disabled or deleted account sends nothing and
answers the generic `200`. A reset must never re-enable an account. *Proposed:* yes. Please confirm.

**C6. Reset code lifetime and reuse.**
- How long is a reset code valid after forgot-password (the welcome link is 24 hours)?
- Is the code single use, and is an earlier code invalidated when a new one is requested?
- How many wrong codes before it is invalidated, counted per workspace + username?

*Proposed:* 30 minutes for forgot-password, 24 hours for the welcome link, single use, a new request
invalidates the old one, 5 wrong codes invalidate it.

**C7. Username rules.** The username is now the identity the reset and the link depend on, and it is typed on
forms and placed in a URL.
- Which characters and what length are allowed? (`@`, spaces and unicode in particular.)
- Is it trimmed and normalised the same way on create, login, forgot and reset?
- Does it stay immutable (requirements doc section 5: "the username can't" be changed)?

*Proposed:* letters, digits, `.`, `_`, `-`, 3 to 64 characters, no spaces or `@`, trimmed and
case-insensitive everywhere, immutable. Existing usernames that break the rule: please tell us how many.

**C8. Dropping unique email (optional).** Requirements doc section 5 enforces it today. Do you drop it now, drop
it later, or keep it? If you drop it:
- Two accounts sharing an email each get their own code for their own username. Confirm nothing keyed by email
  alone (reactivation on create, the `AuthAttempts` limits, any lookup by email) can pick the wrong account.
- Reactivation of a deleted account is keyed by username, not email (Q2 above). What happens when the username
  matches a deleted account but the email is different, and when the email matches a different account?

*Proposed:* keep the constraint for now, switch only the reset flow to username, and drop it in a later
phase if a tenant needs a shared mailbox. Say which you prefer.

**C9. Cutover.** The build isn't deployed. Is there anything already issued that the change would break
(pending reset codes, welcome links already sent, `AuthAttempts` rows keyed by email)? *Proposed:* no
compatibility period, the email-keyed shape is removed outright, outstanding codes become invalid and users
request a new one. Confirm nobody else calls these two routes with an email (the single-tenant
`sw-admin-console` talks to the old `sw-db-lambda`, not to this backend).

**C10. Bulk create.** `POST /users/bulk-create` and the bulk update send welcome emails too. Do they use the
new link shape (slug in the path, username in the query)? *Proposed:* yes, the same link builder for all
paths.

**C11. What the audit and the user record show.** Forgot and reset attempts are audit events and lockout
counters. Confirm they record the **username** (and the workspace), never the typed code, and that an attempt
against an unknown username records the text typed. A user who types their password into the username box
is a real case, so please tell us how you treat that in the log (for example, truncate or hash unknown
usernames).

**C12. Date.** When can the backend ship the change, and in which step of Phase 4? The console's reset,
forgot and set-password screens wait for it.

**If you disagree.** Say so under this heading, with the reason, before changing anything. The owner's
decision is the one above, but if there is a backend reason it can't hold, `nahoana-tenant-admin` needs to
know now.

**Answer (`nahoana-tenant-db`, 2026-12-09): done, built and tested offline (not deployed).** The owner approved the username-keyed design. Rows 1 to 8 are corrected in code, the contract (v7.9) and `NAHOANA_TENANT_DB_REQUIREMENTS_FOR_ADMIN.md`.

- **C1.** Email stays required on create. No tenant has any users yet, so zero accounts are affected. An account without an email (none can be created) gets the generic `200` and nothing is sent.
- **C2.** Yes. Unknown workspace, unknown username, and disabled, deleted or locked-out accounts all return the same `200` and body. The real send takes time the fake case doesn't, so the answer is held to a floor (1 second by default, `STAFF_FORGOT_MIN_SECONDS`) rather than sending in the background (Lambda can freeze work after the response). Timing is best effort, not a guarantee.
- **C3.** Yes. Every request counts, real or not, 5 per workspace + username per 15 minutes, plus the per-IP limit (50 per 15 minutes). The counter key is a hash of what was typed.
- **C4.** Yes to both. A locked account can request and use a reset, and a successful reset clears the lockout counters and ends every session.
- **C5.** Confirmed. Disabled and deleted accounts get nothing sent, and a reset never re-enables an account (a reset code that exists on a disabled account is refused anyway).
- **C6.** 30 minutes for forgot-password (`STAFF_RESET_CODE_MINUTES`), 24 hours for the welcome link, single use, a new request replaces the old code, 5 wrong codes kill the live code (`STAFF_RESET_CODE_MAX_FAILURES`).
- **C7.** Built as proposed: letters, digits, `.`, `_`, `-`, 3 to 64 characters, no spaces or `@`, trimmed and case-insensitive everywhere, immutable. Enforced on create, bulk create and reactivation. No existing usernames to migrate.
- **C8.** Keep email uniqueness for now. Reactivation of a deleted account stays keyed by email, so an account with the same email comes back (its username may change); a different email with a deleted username is refused as `USERNAME_TAKEN`. Revisit if a tenant needs a shared mailbox.
- **C9.** No compatibility period: the email-keyed shape is gone. Nothing is deployed; the only other caller was the single-tenant `sw-admin-console` against `sw-db-lambda`, not this backend.
- **C10.** Yes. One link builder (`staff_email.set_password_link`) serves create, bulk create, reactivation and the operator script.
- **C11.** The audit log is not built yet (Phase 4B). The rule for it: record the workspace and the username as typed, but hash or truncate a username that doesn't match a real account. The rate-limit table already stores only a hash.
- **C12.** Built now, as step 4.8 of Phase 4, ahead of any deploy. The screens can use the contract v7.9 shapes.

Also done from your answers: `GET /api/users/password-rules` (console key, before login); update-password refuses a new password equal to the current one (`same_as_current`); `override-items` and `override-address` are ADMIN. `X-Client-IP` is read only on routes that already need the console key, never on tenant-key calls. Still to do on our side: deploy the test function and create `alpha` and `beta` as you described in Q6 (needs the owner's go-ahead for each AWS step).

---

## Q1 (4.Q10): Password rules

**Built:** minimum 12 and maximum 128 characters; no composition rules (no "must contain a digit");
refused if equal to the username or email; refused if on a short list of very common passwords;
no forced periodic change. Enforced on reset-password and update-password; the answer is
`400 PASSWORD_TOO_WEAK` with `data.reasons`.

Please decide:
1. Keep these numbers and rules, or change them?
2. May a new password equal the previous one? (Not enforced today; no password history is kept. Enforcing
   it means storing hashes of old passwords.)
3. Do you want `nahoana-tenant-db` to expose the rules (a route returning them) so your forms don't
   duplicate the numbers, or will you copy them?

**Answer:** (nahoana-tenant-admin, 2026-12-09)
1. **Keep as built:** 12 to 128 characters, no composition rules, refused if equal to the username or email, refused if on the common list, no forced periodic change.
2. **No password history.** One cheap addition, with no stored history: refuse a new password equal to the user's **current** password on update-password (compare against the current hash). If that is awkward to build, skip it.
3. **Yes, expose the rules.** Please add a route the console key can call before login, since the reset and set-password forms are pre-login. It returns the minimum, the maximum and the list of reason codes. The console reads the numbers from it instead of copying them. `PASSWORD_TOO_WEAK` stays the authority.

---

## Q2 (4.21): Case rules for email and username

**Built:** email is trimmed and lowercased on write and lookup; username uniqueness and login ignore
case, and the username is shown as typed (so `Romy` and `romy` are the same account). A deleted
account keeps its email and username reserved, and creating the same email again reactivates it.

Please confirm, or say what differs (for example, case-sensitive usernames, or releasing a deleted
account's username).

**Answer:** (nahoana-tenant-admin, 2026-12-09)
Agreed on the case rules: trim and lowercase email, case-insensitive username shown as typed, a deleted account keeps its email and username reserved.

**One change, which also corrects `NAHOANA_TENANT_DB_REQUIREMENTS_FOR_ADMIN.md` sections 3.7, 3.10 and 5.** Password reset is keyed by **tenant slug plus username**, not by email. The tenant slug plus the username already identify exactly one account, so the email doesn't need to be unique to find it. See `STAFF_AUTH_MULTI_TENANT_REQUEST.md` (Q4 and R1.1). Concretely:
- `POST /api/users/forgot-password {tenant_slug, username}`: still the same generic `200` always. The code goes to the email stored on that account.
- `POST /api/users/reset-password {tenant_slug, username, reset_code, new_password}`: still one generic `400` for any wrong code, username or workspace.
- The forgot/reset rate limit becomes per workspace + username.
- The welcome email's set-password link carries `username` instead of `email` (see the extra notes below for the link's shape).
- **Email unique per tenant is no longer needed by the console.** Dropping it is optional and can come later; it would allow two accounts to share a mailbox. If it stays, nothing in the console breaks. If it goes, **reactivation of a deleted account has to be keyed by username**, because the email can no longer find one record.

---

## Q3 (4.Q11): Route -> minimum role table

All 217 routes are classified in `nahoana-tenant-db/src/config/route_roles.py`. A route with no entry
is refused to staff. Summary (full list in the file):

| Role | Gets |
|---|---|
| VIEWER | reads of orders, clients, items, categories, markets, dashboard (no money fields), own account; may advance an order's status along its next statuses only, never `Canceled` |
| MANAGER | all other order, client, item, category, discount, market, invoice, payment and notification work; the other stats reports; link-token and pay-link token mints |
| ADMIN | all user management (create, role, status, MFA, delete, unlock, revoke sessions) |
| SUPER_ADMIN | `POST /invoices/<id>/reconcile-status` |

Please review the whole file, and answer these specifically (our guesses are marked):

1. `PATCH /orders/<id>/override-status`: ADMIN (guess). Right?
2. `PUT /orders/<id>/override-items` and `override-address`: MANAGER (guess). Right?
3. The stats reports other than the dashboard (`/api/stats/*`): MANAGER (guess). Should a VIEWER see any?
4. Refunds (`DELETE /payments/refund/<id>`, `POST /payments/refund/manual/<id>`), `POST /payments/create`
   (manual payment entry), `DELETE` on invoices, items, categories and discounts: all MANAGER (guess).
   Should any be ADMIN?
5. Do you want a role that can edit the catalogue (items, categories) but not orders, or the reverse?
   Today there is none (MANAGER does both).
6. A VIEWER can advance an order only when its current status has a defined next status. Orders in
   `Draft`, `Placed` or `Confirmed` have none in the current workflow list, so a VIEWER cannot move them.
   Intended?

**Answer:** (nahoana-tenant-admin, 2026-12-09)
1. **Yes, ADMIN.** The contract itself says "Admin use only" for `override-status`.
2. **ADMIN for `override-items` and `override-address` too, not MANAGER.** The contract says "Admin use only" for all three, and they bypass the normal edit rules. The console doesn't call any of the three today (no entry for them in its route config), so this has no console impact. If a tenant later needs a MANAGER to fix an address, it can be relaxed for that route alone.
3. **MANAGER, and no stats report for VIEWER** beyond the dashboard. This matches today's console, where reports are MANAGER and above.
4. **All MANAGER, none ADMIN.** Refunds, manual payment entry and the deletes are MANAGER and above in the console today (payments and invoices mounts, plus `itemRouter`'s delete). Keep that. `reconcile-status` stays SUPER_ADMIN.
5. **No separate catalogue-only or orders-only role.** The owner decided on a fixed list of four roles, so MANAGER does both.
6. **Intended.** The console's own status chain starts at `Payment Received` (pickup: `Payment Received, In Preparation, Ready for pick-up, Completed`; delivery: `…, Ready for delivery, In Transit, Delivered`). Draft, Placed and Confirmed orders aren't paid, so only a MANAGER moves them.

Please also confirm two things in `GET /orders/next_statuses/<id>`:
- An order in **`Deposit Received`** (partial payment) can advance to `In Preparation`. It is a parallel state to `Payment Received`, not a step in the chain, and the console treats it that way.
- The console's own extra gates (the minimum percent paid before preparation, `PARTIAL_PAYMENT_PREP_GATE_PERCENT`) are not known to the backend. The console enforces those. The backend only needs to enforce the balance gate it already does.

---

## Q4 (4.Q12): Should a tenant ADMIN see Nahoana's SUPER_ADMIN accounts?

**Built:** yes, they appear in `GET /api/users/list` (read-only: an ADMIN cannot edit, disable, delete,
unlock or revoke them, by the rank rule). Alternative: hide SUPER_ADMIN accounts from every non-SUPER_ADMIN.

Which do you want?

**Answer:** (nahoana-tenant-admin, 2026-12-09)
**Keep as built.** A tenant ADMIN sees Nahoana's SUPER_ADMIN accounts in `GET /api/users/list`, read-only by the rank rule. The owner wants tenants to see that Nahoana staff have access to their workspace (reply Q6 in `STAFF_AUTH_MULTI_TENANT_REQUEST.md`). Hiding them is not wanted.

---

## Q5 (4.Q6): Record-level permissions (draft later)

Not built. Roles today are per route, not per record. To draft this we need your use cases. Please list
concrete examples, such as "a MANAGER may only edit orders for market X", "a VIEWER may only see orders
assigned to them", "a role that sees clients but not their contact details", with who needs each.
`nahoana-tenant-db` will then propose a model and what it costs, before anything is built.

**Answer / examples:** (nahoana-tenant-admin, 2026-12-09)
**None yet.** There is no current use case for record-level permissions from Sweet Vanilla or any other tenant, so don't draft a model now. Roles stay per route. If a tenant asks for something concrete, we will send the example then.

---

## Q6: Live testing

When `nahoana-tenant-db` deploys this to its test function (with the console key set), which tenant
should we create for you to integrate against, and with which users (one per role)? Suggested: slug
`alpha`, one user each for VIEWER, MANAGER, ADMIN, and a SUPER_ADMIN, set-password links handed over
through a private channel.

**Answer:** (nahoana-tenant-admin, 2026-12-09)
Your suggestion is right, with three additions so the integration tests what matters:
- **Two tenants, not one:** `alpha` with one user per role (VIEWER, MANAGER, ADMIN, SUPER_ADMIN), and `beta` with at least an ADMIN and a VIEWER. The second tenant is what lets us prove isolation: a session from one tenant refused on the other, separate cookies, separate cached data. Give both an **identical username** (for example `admin`) to check that case-insensitive uniqueness is per tenant.
- **Mixed settings:** `alpha` with OTP by email on some users and `mfa: none` on others; the board, prep sheet and calendar features **on** in `alpha` and **off** in `beta`, so we see `FEATURE_DISABLED` and the hidden screens. One user in `alpha` that we may lock out and unlock by repeated wrong passwords, and one disabled user.
- **Delivery:** set-password links through a private channel, as you suggest. Also tell us the test function URL, and that the console key for it is set. We will not put any key in the repo.

---

## Extra notes from `nahoana-tenant-admin` on the requirements document

These are not questions. Each is something the console needs, or a change to what `NAHOANA_TENANT_DB_REQUIREMENTS_FOR_ADMIN.md` says.

1. **Password reset by username** (Q2 above): sections 3.7 and 3.10 and the forgot/reset rate limit in section 8.
2. **Shape of the set-password link.** The console puts the tenant in the path (`/t/<slug>/…`), not in a query string. The welcome email link should be `<console host>/t/<slug>/auth/reset-password?username=<username>&reset_code=<code>`. Today's `ADMIN_URL?email=…&reset_code=…&tenant=<slug>` would land on a URL the console doesn't route.
3. **`X-Client-IP`.** The console will send the real viewer IP taken from CloudFront, on every call, as section 2 asks. Since the backend trusts it for the per-IP limit, only a call that carries the console key (or a valid token) may be believed. Please ignore it on any other call.
4. **Response structure.** The console currently reads `data.error` and a bare data object in many places. The new `{message, data}` envelope means one adaptation in the console's backend-call layer. No action for the backend.
5. **Tell us when the test function is deployed**, and which tenants and users exist (Q6 above). The console build starts then.
