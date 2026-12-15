# How staff sign in (and get the bearer token)

For the shared admin console, scripts that act as a staff user, and Nahoana operators. Postman: `postman/nahoana-tenant-db.auth.collection.json` (staff) and `postman/nahoana-tenant-db.platform.collection.json` (operators, section 10 of [HOWTO_POSTMAN.md](HOWTO_POSTMAN.md)). Contract: `API_CONTRACT.md` section 10 (Users).

## The flow

| Step | Call | Answer |
|---|---|---|
| 1 | `POST /api/users/login` with the **console key** and `{tenant_slug, username, password}` | No MFA: `access_token` and `expires_at`. MFA: `mfa_required: true` and a `challenge_token` (valid 5 minutes); a 6-digit code is emailed. |
| 2 (MFA only) | `POST /api/users/verify-otp` `{challenge_token, otp}` | `access_token`. 5 wrong codes kill the challenge; `POST /api/users/resend-otp` sends a new code, 3 times at most. |
| 3 | Every staff call: `X-API-KEY: <console key>` and `Authorization: Bearer <access_token>` | The token is checked on every call: session, user (still active), tenant (still active) and role, all from our records. |
| 4 | `POST /api/users/token/refresh` | Extends the token. |
| 5 | `POST /api/users/logout` | Ends the session. Idempotent. |

Who must use MFA: any user whose `mfa` is `email`, and **every SUPER_ADMIN** (Nahoana staff, operators included) whatever their setting.

## Timing

| | Default | Env |
|---|---|---|
| Token lifetime | 30 minutes | `STAFF_SESSION_MINUTES` |
| Refresh opens | last 10 minutes of the token | `STAFF_REFRESH_THRESHOLD_MINUTES` |
| Absolute cap from sign-in | 4 hours, then sign in again with a new code | `STAFF_ABSOLUTE_MAX_MINUTES` |
| MFA challenge | 5 minutes | `STAFF_CHALLENGE_MINUTES` |

A refresh before the last 10 minutes changes nothing (the answer is the unchanged `expires_at`). The same timing applies to Nahoana operators: there is no operator-specific timing (owner decision, 2026-12-15).

## Lockout and limits

Five failed passwords in 15 minutes lock the account (a SUPER_ADMIN or ADMIN unlocks it with `POST /api/users/<id>/unlock`). Per-IP and per-account limits answer `429` with `Retry-After`. A wrong password, an unknown user and an unknown workspace all answer the same `401`, so nothing reveals which exists.

## Passwords

`POST /api/users/forgot-password` `{tenant_slug, username}` always answers `200`; a reset code is emailed only if the account exists and is active. `POST /api/users/reset-password` `{tenant_slug, username, reset_code, new_password}` sets it and ends every session of the user. `POST /api/users/update-password` changes your own (other sessions end). `GET /api/users/password-rules` lists the rules. A new user receives a set-password link (valid 24 hours).

## Nahoana operators

Same flow against the operator tenant's slug (`nahoana`). The resulting bearer token plus the platform key opens `/api/platform/*`; see [HOWTO_PLATFORM_OPERATORS.md](HOWTO_PLATFORM_OPERATORS.md). The token of an operator who is disabled, or whose operator tenant is inactive, stops working at once.

## Postman

Import `postman/nahoana-tenant-db.auth.collection.json` and your environment (`scripts/postman_env.py`), fill `staff_password`, run **1. Sign in > Login**; for an MFA user then **(optional) Verify the emailed code**. `access_token` is saved for the other requests (and for every other collection's staff folders). Requests named `(manual)` need a code only a mailbox holds. Checked offline by `tests/test_postman_collections.py auth`.
