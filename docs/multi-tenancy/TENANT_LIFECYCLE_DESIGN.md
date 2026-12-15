# Tenant lifecycle, and Nahoana as super-admin on every tenant

| | |
|---|---|
| Status | **Design for the owner to decide** (nothing here is built unless marked "built") |
| Request | Owner, 2026-12-14: "need to figure out the tenants lifecycle. nahoana is a super-admin always on all tenants." |
| Related | [Phase 7](PHASE_07_TENANT_LIFECYCLE.md) (platform API, offboarding: built), 7.Q8 (who may call the platform API), [Phase 4](PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md) (staff accounts and roles) |

## 1. The rule to design around

**Nahoana is a super-admin on every tenant, at every stage of the tenant's life.** Stated as invariants:

1. From the moment a tenant exists, at least one Nahoana operator can act as SUPER_ADMIN in it.
2. Nobody on the tenant's side can remove, disable, demote or lock out that access. Only Nahoana can.
3. Everything a Nahoana operator does is recorded as Nahoana staff (`platform_staff`, the operator's identity), in the tenant's own audit log and in the platform log.
4. Adding or removing a Nahoana operator is one action, not one per tenant.
5. The access follows the tenant through every state below, for as long as the tenant's records exist.

## 2. What exists today (built)

| Piece | State |
|---|---|
| Role `SUPER_ADMIN` (rank 3, above ADMIN). A tenant ADMIN cannot grant it, edit it, disable or delete it (`check_can_grant`, `check_can_act_on` in `user_logic.py`), so a SUPER_ADMIN is Nahoana staff **by construction**. | built |
| Audit marks every SUPER_ADMIN action `platform_staff: true`; SUPER_ADMIN always needs an emailed code at login. | built |
| A SUPER_ADMIN account **per tenant**: `scripts/provision_all.py` creates one fixed account (`yha`, SUPER_ADMIN) in every tenant of a tenant file; `scripts/tenant_users.py create --role SUPER_ADMIN` adds more, one tenant at a time. `provision_tenant.py` alone creates none. | built, manual |
| Tenant lifecycle states `active`, `suspended`, `offboarding`, `deleted`; platform API to move between them (Phase 7). | built |

## 3. Gaps against the rule

| # | Gap | Breaks |
|---|---|---|
| G1 | The Nahoana account is a **separate user in every tenant**, each with its own password and code. A new Nahoana operator means N accounts; a leaver means N deletions, and one missed tenant keeps the access. | 4 |
| G2 | **Nothing guarantees** a Nahoana SUPER_ADMIN exists: a tenant created with `provision_tenant.py` alone has none, and another SUPER_ADMIN may delete the last one. | 1, 2 |
| G3 | **A suspended or offboarding tenant cannot be entered**: console login refuses any tenant that is not `active` (`resolve_tenant`), including for Nahoana, exactly when support needs to look. | 5 |
| G4 | The platform API is reached with a shared key and a typed name (`X-Platform-Operator`). That is not an identity (7.Q8), and it is separate from the SUPER_ADMIN accounts above. | 3 |
| G5 | A tenant's own users list shows the Nahoana accounts (4.Q12 says that is intended); whether tenants should see them by name is a decision, not a gap. | |

## 4. Two ways to meet the rule

**Option A: keep one account per tenant, and automate it.**
Provisioning always creates the Nahoana accounts for every operator on a list; a script adds or removes an operator in all tenants; a guard refuses deleting the last Nahoana SUPER_ADMIN. Smallest change, nothing new to build in the console. Cost: N passwords and codes per operator, N places a leaver can be missed, and still no single identity for the platform API.

**Option B (recommended): one platform-level operator identity that is SUPER_ADMIN everywhere.**
- A platform table `PlatformOperators` (operator id, username, email, password hash, status), operators created only by a script run with AWS access. Always an emailed code at login.
- Operators sign in once (platform login) and get an operator token. They either call the platform API with it (together with the platform key) or **enter a tenant** (`POST /api/platform/tenants/<tenant_id>/enter`): the API issues a normal staff session in that tenant with role SUPER_ADMIN, carrying the operator's identity. The console treats it as any staff session (a tenant picker is the console's change).
- Nothing is created in the tenant: a new tenant is accessible at once (invariant 1), a tenant's own users cannot touch it (2), every audit event names the operator (3, and it closes G4), removing an operator is one disable that kills their tokens everywhere (4), and the rule that decides which states can be entered is one line (5).
- Costs: a new table, a platform login and a session kind, the enter route, and a console change (a tenant picker and a "you are acting as Nahoana in <tenant>" banner). The existing per-tenant SUPER_ADMIN accounts keep working during the move.

I recommend B: A repeats the same account N times and leaves G4 open; B is also what 7.Q8 needs, so the platform API and the console share one identity.

## 5. The lifecycle, with Nahoana's access in each state

| State | How a tenant gets there | Who can do it | Tenant's keys and staff | Nahoana (target) | Built |
|---|---|---|---|---|---|
| (none) → **active** | `provision_tenant.py` / `provision_all.py` (tenant row, slug, keys, settings, first users) | operator with AWS access | work | can enter at once (invariant 1) | script; first Nahoana account only via `provision_all.py` |
| **active** → **suspended** | `POST .../suspend` (reason) | platform operator | refused (`401`; staff at once, keys within 60 s) | **can enter** (support, billing, investigation); read-mostly by default | API built; entry not |
| **suspended** → **active** | `POST .../reactivate` | platform operator | work again | as active | built |
| **active/suspended** → **offboarding** | `POST .../offboard` (export to the private bucket, then stop; `delete_after` = +90 days) | platform operator | refused | **can enter read-only** (to answer the tenant's questions about their data) | API built; entry not |
| **offboarding** → **active** | `POST .../reactivate` (cancels the offboarding) | platform operator | work again | as active | built |
| **offboarding** → **deleted** | `POST .../delete` after 90 days and with the export still in the bucket | platform operator | gone | **no entry** (nothing left); the platform log keeps the trail | built |
| **deleted** | terminal; the registry row stays, settings cleared | | | none | built |

Not in the table, to decide: a **`pending`** state for a tenant that is provisioned but not yet configured (keys refused until `validate` passes and Nahoana marks it live), so a half-configured tenant cannot take orders. Today a new tenant is `active` straight away and `tenant_settings.py validate` is a manual gate.

## 6. Decisions needed

| # | Question | Recommendation |
|---|---|---|
| D1 | Option A or B (section 4)? | B. |
| D2 | May a Nahoana operator enter a **suspended** tenant, and an **offboarding** one (read-only)? | Yes to both; suspended read-mostly, offboarding read-only; never `deleted`. |
| D3 | Must at least one Nahoana operator exist before a tenant can go live, and should the last one be undeletable? | Yes: provisioning fails without one (A) or is automatic (B); a guard refuses removing the last. |
| D4 | Do tenants see Nahoana operators in their user list, and by what name (a generic "Nahoana Support" or the operator's own)? | Generic label in the tenant's list; the real identity in the audit log. |
| D5 | Add the `pending` state (section 5)? | Yes, before the first external tenant. |
| D6 | Scripts and CI that call the platform API: a service-account operator (with its own long-lived token, flagged as a service in the audit), or the key-only path for a few read-only routes? | Service-account operator; no key-only path. |
| D7 | Who are the first Nahoana operators, and how are they created (a script run with AWS access)? | Names from you; script. |

### Outcome (2026-12-14)

Owner chose **B with defaults**. Taken as recommended: D1 B; D2 yes (read-only for suspended and offboarding, never deleted); D4 generic label (a support entry, configurable) in the tenant, real identity in the audit log. **Built:** operators, support entries, `enter`. **Built 2026-12-15:** D3's last-operator guard (`409 LAST_OPERATOR`) and the operator tenant as a fixed constant `nahoana`; operator session timing unchanged (normal staff timing). **Not built:** D5 `pending`, D6 service accounts (use a named operator for now), D7 (names from the owner, created with `scripts/tenant_users.py`). **Deviation:** operators are SUPER_ADMIN users of the operator tenant, not a separate `PlatformOperators` table, so login, MFA, lockout and revocation are reused. How-to: `docs/HOWTO/HOWTO_PLATFORM_OPERATORS.md`.

Once D1 to D3 are answered I will build the chosen option, update the Phase 7 doc (7.Q8) and the API contract, and add the tests.
