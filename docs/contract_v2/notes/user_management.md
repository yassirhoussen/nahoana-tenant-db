**Request bodies.** Every `/api/users` route declares its body, so the field tables in the reference list each field with its type and limits. A missing required field, a wrong type, a value outside an enum or an unknown field is `400 VALIDATION_FAILED` with `data.errors[]` (section 4). Business rules (rank, last admin, taken email or username, password strength) are answered with their own `error_code`. What each route reads:

| Route | Body |
|---|---|
| `POST /api/users/login` | `tenant_slug`, `username`, `password` (all required) |
| `POST /api/users/verify-otp` | `challenge_token`, `otp` |
| `POST /api/users/resend-otp` | `challenge_token` |
| `POST /api/users/forgot-password` | `tenant_slug`, `username` (may also hold the account's **email address**: a value with `@` is looked up by email, since a username never contains one). Always answers the same generic message, whether or not the account exists. The code is emailed (valid 30 minutes, 5 wrong tries kill it) |
| `POST /api/users/reset-password` | `tenant_slug`, `username` (or the account's email, as in forgot-password), `reset_code`, `new_password` (and optionally `confirm_password`) |
| `POST /api/users/update-password` | `current_password`, `new_password`. The new one may not equal the current one (`PASSWORD_TOO_WEAK`, reason `same_as_current`) |
| `POST /api/users/create` | `username` (3 to 64 characters: letters, digits, `.` `_` `-`), `email`, `firstname` or `first_name`, `lastname` or `last_name`, `phone`, `role` (default `VIEWER`), `status`, `mfa`, `client_id`. No password: a set-password link is emailed. An email that belongs to a deleted account reactivates it (`200` instead of `201`). `EMAIL_TAKEN` / `USERNAME_TAKEN` are `409` |
| `PUT /api/users/update/<user_id>` | profile only: `firstname`/`first_name`, `lastname`/`last_name`, `email`, `phone` |
| `PUT /api/users/<user_id>/status`, `/mfa`, `/role` | exactly `status`, `mfa` or `role` |
| `POST /api/users/bulk-create`, `PUT /api/users/bulk-update` | one object or a list; partial success: the answer has `created[]` / `updated[]` and `errors[]`, and the status is `200`/`201` as long as the request itself parsed. Inspect `errors[]` |

`mfa` is one of `none`, `email`, `sms`, `push`, `otp`; in practice `none` and `email` are what the sign-in flow completes. Roles and what each may do: see section 3 of the overview. Below `ADMIN` a user reaches only their own account; an `ADMIN` cannot act on a user of higher rank. The last active `ADMIN` of a tenant cannot be demoted, disabled or deleted (`LAST_ADMIN`). Revoking sessions, changing the role, disabling or deleting a user ends their live sessions at once.

**Sign-in throttling.** Failed sign-ins lock the account for a period (`locked`, `locked_until` on the user); `POST /api/users/<user_id>/unlock` (ADMIN) clears it. Forward the end user's address in `X-Client-IP` so the throttle is per person, not per console server.

**Account audit for an ADMIN.** `GET /api/audit/user-events?from=&to=` (a signed-in ADMIN or SUPER_ADMIN session, never a key; same window rules, filters and pagination as `GET /api/audit/events`) lists only account and sign-in events of the session's tenant: `login_success`, `login_failure`, `account_locked`, `account_unlocked`, `logout`, `session_revoked`, `password_reset`, `password_changed`, `user_created`, `user_updated`, `user_role_changed`, `user_status_changed`, `user_mfa_changed`, `user_sessions_revoked`, `user_deleted`. An `event_type` outside that set is `400`. Reading is itself audited (`audit_read`). The full log and the CSV export stay SUPER_ADMIN only.
