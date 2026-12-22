"""Postman collection for the workspace's own public/branding info (/api/tenants)."""
from scripts.postman.builder import collection, common_folders, folder, req


def build():
    c = common_folders()
    return collection(
        "nahoana-tenant-db: workspace info",
        "What a shop front or a sign-in form shows about a workspace. See docs/HOWTO/HOWTO_POSTMAN.md.",
        {"access_token": ""},
        c["health"],
        folder(
            "1. Public",
            req("Public info by slug (console key)", "GET", "/api/tenants/public/{{tenant_slug}}", key="console_key", expect=200,
                desc="Name, locale and (only for a `full` public_mode tenant) branding: no keys, no settings."),
            req("Unknown slug (404)", "GET", "/api/tenants/public/no-such-workspace", key="console_key", expect=404),
        ),
        folder(
            "2. Current workspace (staff session)",
            c["login"],
            req("Current workspace: settings, features, store", "GET", "/api/tenants/current", key="console_key", bearer=True, expect=200,
                desc="`features` lists the switches, among them `multi_category` and `shared_customization_groups` (both off unless the tenant has them on).",
                tests=["pm.test(\"features carry the two sharing switches\", function () { const f = pm.response.json().data.features; pm.expect(f).to.have.property(\"multi_category\"); pm.expect(f).to.have.property(\"shared_customization_groups\"); });"]),
            req("Current workspace, admin key", "GET", "/api/tenants/current", expect=200),
            req("Operating settings (VIEWER sees the business rules, ADMIN also email, urls, limits)", "GET", "/api/tenants/current/settings",
                key="console_key", bearer=True, expect=200,
                desc="`{config_version, settings}`. Never a secret. Below ADMIN, `email` is only `sender` and `sender_verified`. Refetch when `X-Tenant-Config-Version` changes."),
            req("Operating settings, admin key (every section)", "GET", "/api/tenants/current/settings", expect=200),
            req("Operating settings: storefront key (403)", "GET", "/api/tenants/current/settings", key="ecom_key", expect=403),
        ),
    )
