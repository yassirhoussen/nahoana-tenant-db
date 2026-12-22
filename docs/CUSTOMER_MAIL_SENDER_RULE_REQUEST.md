# Customer mail never uses the shared sender (owner rule, 2026-12-22)

Raised 2026-12-22 by the owner while sizing `INVOICE_EMAIL_ROUTES_REQUEST.md`. Status: **built, deployed to `test-nahoana-tenant-db`, not on prod.**

## Request

- **Staff mail** (sign-in: OTP, password reset, set-password; counted by `limits.staff_emails_per_day`) goes from the platform's shared SES identity (`SES_SHARED_SENDER`), whatever the tenant's own sender is.
- **Customer mail** (order confirmation, update, payment receipt, inquiry, waitlist, and the planned invoice and balance-reminder mail; counted by `limits.emails_per_day`) goes from the **tenant's own sender**, and **never** from the shared sender.
- A tenant's sender is **added to SES and verified before the tenant exists.** The rule is enforced when the tenant is created and written into the tenant HOWTO.

## Gap found

- `resolve_sender()` used one rule for every mail: the tenant's own sender when set and verified, else the shared sender. So a tenant with no sender sent customer mail "from Nahoana", and a tenant with an own but unverified sender also broke staff sign-in (OTP, reset) because staff mail used the same rule.
- `email.sender` was optional and `provision_tenant.py` created tenants without checking SES.

## Change

| Where | Change |
|---|---|
| `src/services/email_service.py` | `resolve_sender(staff=False)`. `staff=True` always uses `SES_SHARED_SENDER`. Customer mail needs `email.sender` **and** `email.sender_verified`; otherwise `SenderUnavailableError` (logged `[email_sender_unavailable]`, the triggering request is unaffected). No fallback. `send_email(staff=True)` passes the flag. |
| `src/models/tenant/tenant_settings.py` | `EmailSettings.sender` is a **required** setting (`TenantSettings.validate` and `tenant_settings.py validate` report it). |
| `scripts/lib/ses_sender.py` (new) | `sender_status(sender)`: SES status of the address and its domain; verified when either is `Success`. |
| `scripts/provision_tenant.py` | `require_verified_sender()` runs after the confirmation prompt and before any write: refuses a new tenant with no `email.sender`, or one that is not a verified SES identity (nothing written, not even the slug claim); on success stores `sender_verified: true`. No bypass flag. |
| `scripts/tenant_settings.py` | `verify-sender` uses the shared helper and exits `1` when no sender is set. Changing `email.sender` still resets `sender_verified`. |
| Docs | `HOWTO_CREATE_TENANT.md` Step 0 item 4, the `sender` field row, troubleshooting; `HOWTO_TENANT_ONBOARDING_OFFBOARDING.md` (sender required, step 3 first adds it to SES, step 7 is for changes); `CLAUDE.md` (Email sender, `SES_SHARED_SENDER`); `DB_TEAM_QUESTIONS.md` question 2. |

No API route or response changes, so the contract version is unaffected.

## Existing tenants and the test rollout

Existing test tenants had no sender, so their customer mail would fail after the deploy. Done on 2026-12-22 on `test-nahoana-tenant-db`:

| Tenant | Sender (each verified in SES, then `verify-sender`) |
|---|---|
| `alpha` | `ya.nahoana+alpha-bakery@gmail.com` |
| `beta` | `ya.nahoana+beta-bakery@gmail.com` |
| `bakery`, `clothing`, `brewery` (e2e) | `ya.nahoana+e2e-bakery@gmail.com`, `...e2e-clothing@...`, `...e2e-brewery@...` |
| `nahoana` (operator, not yet on test) | `ya.nahoana+nahoana@gmail.com`, verified in SES; set in `deploy/tenants/tenants.json` |

Each plus-address is its own SES identity (a verified `ya.nahoana@gmail.com` does not cover them). The files `deploy/tenants/tenants.json` and `scripts/e2e/tenants.py` carry the same senders, so re-provisioning works. Also fixed on the way: `brewery`'s `partial_payment.due_days_before` had 3 entries for a 2-instalment schedule (now `["order", 7]`).

**Prod:** nothing deployed. Before the prod deploy every prod tenant needs a verified own sender, or its customer mail stops. Sweet Vanilla uses its own `sweetvanilladelights.ca` identity (already verified in the account).

## Acceptance

- A new tenant with no `email.sender`, or with a sender that is not a verified SES identity, is refused and nothing is written (`tests/test_provision_tenant.py`, `check_sender_rule`).
- A tenant created with a verified sender has `sender_verified: true` immediately.
- Customer mail from a tenant with no sender, or an unverified one, fails and is logged; the same tenant's OTP and reset mail still goes from the shared sender (`tests/test_tenant_settings.py`).
- The HOWTO states the rule as step 0 of tenant creation.
