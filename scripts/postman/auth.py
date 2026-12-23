"""Postman collection for staff authentication (/api/users/login and friends; docs/HOWTO/HOWTO_STAFF_AUTHENTICATION.md)."""
from scripts.postman.builder import collection, common_folders, folder, req


def build():
    c = common_folders()
    return collection(
        "nahoana-tenant-db: staff authentication",
        "Sign in as a staff user of one tenant (tenant_slug, staff_username, staff_password in the environment) and get the bearer "
        "token (access_token) every staff call needs, with console_key. A user with MFA (every SUPER_ADMIN, Nahoana operators included) "
        "gets an emailed code first: run the (optional) verify request. For Nahoana operators see the 'platform operators' collection. "
        "See docs/HOWTO/HOWTO_STAFF_AUTHENTICATION.md.",
        {"access_token": "", "challenge_token": ""},
        c["health"],
        folder(
            "1. Sign in (console key; saves access_token)",
            req("Password rules", "GET", "/api/users/password-rules", key="console_key", expect=200,
                desc="The lengths and reason codes a sign-up or reset form shows."),
            req("Login", "POST", "/api/users/login", key="console_key", expect=200,
                body={"tenant_slug": "{{tenant_slug}}", "username": "{{staff_username}}", "password": "{{staff_password}}"},
                desc="Without MFA the answer carries access_token and expires_at. With MFA it carries mfa_required and a challenge_token (valid 5 minutes) and a code is emailed: run the next request.",
                save={"access_token": "data.access_token", "challenge_token": "data.challenge_token"}),
            req("(optional) Verify the emailed code", "POST", "/api/users/verify-otp", key="console_key", expect=200,
                body={"challenge_token": "{{challenge_token}}", "otp": "<the 6-digit code from the email>"},
                desc="Only when Login answered mfa_required. Replace otp with the code. Five wrong tries kill the challenge.",
                save={"access_token": "data.access_token"}),
            req("(optional) Resend the code", "POST", "/api/users/resend-otp", key="console_key", expect=200,
                body={"challenge_token": "{{challenge_token}}"}, desc="At most 3 resends per challenge."),
        ),
        folder(
            "2. Use the session",
            req("Who am I: the tenant's settings", "GET", "/api/tenants/current", key="console_key", bearer=True, expect=200,
                desc="Any staff call works the same way: console_key in X-API-KEY and the token as Bearer. The tenant and role come from our records, never from the request."),
            req("Refresh the token", "POST", "/api/users/token/refresh", key="console_key", bearer=True, expect=200,
                desc="A token lasts 30 minutes. Inside its last 10 minutes this extends it by 30, never past 4 hours from the sign-in; before that the answer is unchanged. After 4 hours sign in again."),
        ),
        folder(
            "3. Forgot and reset the password",
            req("Forgot password (always 200)", "POST", "/api/users/forgot-password", key="console_key", expect=200,
                body={"tenant_slug": "{{tenant_slug}}", "username": "{{staff_username}}"},
                desc="The same answer whether or not the workspace or username exists; a reset code is emailed only if it does."),
            req("(manual) Forgot password by email (always 200)", "POST", "/api/users/forgot-password", key="console_key", expect=200,
                body={"tenant_slug": "{{tenant_slug}}", "username": "<the account's email address>"},
                desc="The `username` field also takes the account's email address (a value containing @ is looked up by email, V2-0.0.11). Same generic answer; the code goes to that account's email."),
            req("(manual) Reset the password", "POST", "/api/users/reset-password", key="console_key", expect=200,
                body={"tenant_slug": "{{tenant_slug}}", "username": "{{staff_username}}", "reset_code": "<code from the email>",
                      "new_password": "<a new password>"},
                desc="Replace the code and the password (see Password rules). Every session of the user ends."),
            req("(manual) Change my password (signed in)", "POST", "/api/users/update-password", key="console_key", bearer=True, expect=200,
                body={"current_password": "{{staff_password}}", "new_password": "<a new password>"},
                desc="Changes the signed-in user's own password; their other sessions end. Not available to a Nahoana support session."),
        ),
        folder(
            "4. Refused",
            req("Wrong password (401)", "POST", "/api/users/login", key="console_key", expect=401,
                body={"tenant_slug": "{{tenant_slug}}", "username": "{{staff_username}}", "password": "not-the-password"},
                desc="Five failures in 15 minutes lock the account (15 minutes)."),
            req("Unknown user (401, same answer)", "POST", "/api/users/login", key="console_key", expect=401,
                body={"tenant_slug": "{{tenant_slug}}", "username": "no-such-user", "password": "x"}),
            req("Unknown workspace (401, same answer)", "POST", "/api/users/login", key="console_key", expect=401,
                body={"tenant_slug": "no-such-workspace", "username": "{{staff_username}}", "password": "x"}),
            req("Missing fields (400)", "POST", "/api/users/login", key="console_key", expect=400, body={"username": "{{staff_username}}"}),
            req("Login without the console key (401)", "POST", "/api/users/login", key=None, expect=401,
                body={"tenant_slug": "{{tenant_slug}}", "username": "{{staff_username}}", "password": "{{staff_password}}"}),
            req("Console key but no token (401 SESSION_REQUIRED)", "GET", "/api/tenants/current", key="console_key", expect=401),
            req("A made-up token (401 SESSION_EXPIRED)", "GET", "/api/tenants/current", key="console_key", expect=401,
                headers={"Authorization": "Bearer not-a-token"}),
        ),
        folder(
            "5. Sign out",
            req("Logout", "POST", "/api/users/logout", key="console_key", bearer=True, expect=200,
                desc="Ends this session. Idempotent: an expired or already-ended token still answers 200."),
            req("The token no longer works (401)", "GET", "/api/tenants/current", key="console_key", bearer=True, expect=401),
        ),
    )
