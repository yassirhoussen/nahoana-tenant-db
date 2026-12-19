**Request bodies.** Every `/api/users` route declares its body, so the field tables in the reference list each field with its type and limits. A missing required field, a wrong type, a value outside an enum or an unknown field is `400 VALIDATION_FAILED` with `data.errors[]` (section 4). Business rules (rank, last admin, taken email or username, password strength) are answered with their own `error_code`. What each route reads:

| Route | Body |
|---|---|
| `POST /api/users/login` | `tenant_slug`, `username`, `password` (all required) |
| `POST /api/users/verify-otp` | `challenge_token`, `otp` |
| `POST /api/users/resend-otp` | `challenge_token` |
| `POST /api/users/forgot-password` | `tenant_slug`, `username`. Always answers the same generic message, whether or not the account exists. The code is emailed (valid 30 minutes, 5 wrong tries kill it) |
| `POST /api/users/reset-password` | `tenant_slug`, `username`, `reset_code`, `new_password` (and optionally `confirm_password`) |
| `POST /api/users/update-password` | `current_password`, `new_password`. The new one may not equal the current one (`PASSWORD_TOO_WEAK`, reason `same_as_current`) |
| `POST /api/users/create` | `username` (3 to 64 characters: letters, digits, `.` `_` `-`), `email`, `firstname` or `first_name`, `lastname` or `last_name`, `phone`, `role` (default `VIEWER`), `status`, `mfa`, `client_id`. No password: a set-password link is emailed. An email that belongs to a deleted account reactivates it (`200` instead of `201`). `EMAIL_TAKEN` / `USERNAME_TAKEN` are `409` |
| `PUT /api/users/update/<user_id>` | profile only: `firstname`/`first_name`, `lastname`/`last_name`, `email`, `phone` |
| `PUT /api/users/<user_id>/status`, `/mfa`, `/role` | exactly `status`, `mfa` or `role` |
| `POST /api/users/bulk-create`, `PUT /api/users/bulk-update` | one object or a list; partial success: the answer has `created[]` / `updated[]` and `errors[]`, and the status is `200`/`201` as long as the request itself parsed. Inspect `errors[]` |

`mfa` is one of `none`, `email`, `sms`, `push`, `otp`; in practice `none` and `email` are what the sign-in flow completes. Roles and what each may do: see section 3 of the overview. Below `ADMIN` a user reaches only their own account; an `ADMIN` cannot act on a user of higher rank. The last active `ADMIN` of a tenant cannot be demoted, disabled or deleted (`LAST_ADMIN`). Revoking sessions, changing the role, disabling or deleting a user ends their live sessions at once.

**Sign-in throttling.** Failed sign-ins lock the account for a period (`locked`, `locked_until` on the user); `POST /api/users/<user_id>/unlock` (ADMIN) clears it. Forward the end user's address in `X-Client-IP` so the throttle is per person, not per console server.
