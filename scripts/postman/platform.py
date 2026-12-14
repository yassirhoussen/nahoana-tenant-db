"""Postman collection for /api/platform (docs/HOWTO/HOWTO_PLATFORM_OPERATORS.md): sign in as an operator, call the platform API, enter a tenant."""
from scripts.postman.builder import collection, common_folders, folder, req

OP = {"key": "platform_key", "bearer": "operator_token"}


def build():
    c = common_folders()
    return collection(
        "nahoana-tenant-db: platform operators",
        "For Nahoana operators only (a SUPER_ADMIN user of the operator tenant). Folder 1 gets the operator's bearer token "
        "(operator_token); every platform call then sends platform_key plus that token. Set operator_username, operator_password "
        "and operator_tenant_slug in the environment (scripts/postman_env.py fills the first and last). See docs/HOWTO/HOWTO_PLATFORM_OPERATORS.md.",
        {"operator_token": "", "challenge_token": "", "entered_token": "", "target_tenant_id": "alpha", "support_entry": "nahoana-support", "operator_tenant_id": "nahoana"},
        c["health"],
        folder(
            "1. Operator sign-in (console key; saves operator_token)",
            req("Login", "POST", "/api/users/login", key="console_key", expect=200,
                body={"tenant_slug": "{{operator_tenant_slug}}", "username": "{{operator_username}}", "password": "{{operator_password}}"},
                desc="Same login as any staff user, against the operator tenant. If the account has email MFA the answer has mfa_required and a challenge_token: run the next request. Otherwise it saves operator_token directly.",
                save={"operator_token": "data.access_token", "challenge_token": "data.challenge_token"}),
            req("(optional) Verify the emailed code", "POST", "/api/users/verify-otp", key="console_key", expect=200,
                body={"challenge_token": "{{challenge_token}}", "otp": "<the 6-digit code from the email>"},
                desc="Only when Login answered mfa_required. Replace otp with the code, then send.",
                save={"operator_token": "data.access_token"}),
            req("Refresh the token", "POST", "/api/users/token/refresh", key="console_key", bearer="operator_token", expect=200,
                desc="Tokens are short-lived; refresh instead of signing in again.", save={"operator_token": "data.access_token"}),
        ),
        folder(
            "2. Read the platform (platform key + operator bearer)",
            req("List tenants", "GET", "/api/platform/tenants", expect=200, **OP),
            req("Tenants with a key due for rotation", "GET", "/api/platform/tenants", expect=200, query={"rotation_due": "true"}, **OP),
            req("One tenant", "GET", "/api/platform/tenants/{{target_tenant_id}}", expect=200, **OP),
            req("Platform audit events (last 30 days)", "GET", "/api/platform/audit/events", expect=200,
                query={"from": "{{past_start_dt}}", "to": "{{start_dt}}"}, **OP),
            req("Same list through the console door (console key + bearer)", "GET", "/api/platform/tenants", key="console_key", bearer="operator_token", expect=200),
        ),
        folder(
            "3. Enter a tenant",
            req("Enter the tenant (saves entered_token)", "POST", "/api/platform/tenants/{{target_tenant_id}}/enter", expect=200,
                body={"entry": "{{support_entry}}"}, save={"entered_token": "data.access_token"}, **OP,
                desc="Returns a SUPER_ADMIN session inside the tenant. Use entered_token as the Bearer of any staff call, with console_key. Read-only when the tenant is suspended or offboarding."),
            req("Use it: the tenant's settings", "GET", "/api/tenants/current", key="console_key", bearer="entered_token", expect=200),
            req("Use it: write a category", "POST", "/api/categories/create", key="console_key", bearer="entered_token", expect=201,
                body={"name": "Created by support"}),
            req("Enter with an unknown entry (400)", "POST", "/api/platform/tenants/{{target_tenant_id}}/enter", expect=400, body={"entry": "nobody-here"}, **OP),
            req("Enter through the console door", "POST", "/api/platform/tenants/{{target_tenant_id}}/enter", key="console_key", bearer="operator_token",
                expect=200, body={"entry": "{{support_entry}}"}),
        ),
        folder(
            "4. Suspend, enter read-only, reactivate (changes the tenant: it is reactivated at the end)",
            req("Suspend", "POST", "/api/platform/tenants/{{target_tenant_id}}/suspend", expect=200, body={"reason": "Postman check"}, **OP),
            req("Enter the suspended tenant (read-only)", "POST", "/api/platform/tenants/{{target_tenant_id}}/enter", expect=200,
                body={"entry": "{{support_entry}}"}, save={"entered_token": "data.access_token"}, **OP),
            req("Read still works", "GET", "/api/tenants/current", key="console_key", bearer="entered_token", expect=200),
            req("Write is refused (403 TENANT_READ_ONLY)", "POST", "/api/categories/create", key="console_key", bearer="entered_token", expect=403,
                body={"name": "Must not be created"}),
            req("Reactivate", "POST", "/api/platform/tenants/{{target_tenant_id}}/reactivate", expect=200, **OP),
        ),
        folder(
            "5. Refused",
            req("No bearer (401)", "GET", "/api/platform/tenants", key="platform_key", expect=401),
            req("Platform key with an entered-tenant token (403)", "GET", "/api/platform/tenants", key="platform_key", bearer="entered_token", expect=403),
            req("Tenant admin key (403)", "GET", "/api/platform/tenants", expect=403),
            req("Console key on a platform-key-only route (403)", "POST", "/api/platform/tenants/{{target_tenant_id}}/suspend", key="console_key",
                bearer="operator_token", expect=403, body={}),
            req("Enter the operator tenant (400)", "POST", "/api/platform/tenants/{{operator_tenant_id}}/enter", expect=400, body={"entry": "{{support_entry}}"}, **OP),
        ),
    )
