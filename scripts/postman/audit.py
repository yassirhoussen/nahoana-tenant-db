"""Postman collection for the audit log (/api/audit, SUPER_ADMIN of the tenant; /api/platform/audit, platform key)."""
from scripts.postman.builder import collection, common_folders, folder, req


def build():
    c = common_folders()
    window = {"from": "{{audit_from}}", "to": "{{audit_to}}"}
    return collection(
        "nahoana-tenant-db: audit log",
        "Read the tenant's audit events (a SUPER_ADMIN's staff session: sign in with the 'staff authentication' collection and a "
        "SUPER_ADMIN user) and export them as CSV. The platform log needs the platform key. Windows are ISO 8601 and limited in length. "
        "See docs/HOWTO/HOWTO_POSTMAN.md.",
        {"access_token": "", "audit_from": "", "audit_to": ""},
        c["health"],
        folder(
            "1. Tenant events (console key + SUPER_ADMIN bearer)",
            req("Events in the window", "GET", "/api/audit/events", key="console_key", bearer=True, expect=200, query={**window, "limit": 20}),
            req("Events filtered by type", "GET", "/api/audit/events", key="console_key", bearer=True, expect=200,
                query={**window, "event_type": "record_created"}),
            req("Export as CSV", "GET", "/api/audit/events/export", key="console_key", bearer=True, expect=200, query=window),
            req("Window missing (400)", "GET", "/api/audit/events", key="console_key", bearer=True, expect=400),
            req("Window too large (400)", "GET", "/api/audit/events", key="console_key", bearer=True, expect=400,
                query={"from": "2020-01-01T00:00:00Z", "to": "2026-01-01T00:00:00Z"}),
            req("Account and sign-in events only (ADMIN or SUPER_ADMIN bearer)", "GET", "/api/audit/user-events", key="console_key", bearer=True, expect=200,
                query={**window, "limit": 20}, desc="No money, order or settings events. An `event_type` outside the user-management set is 400."),
            req("User events: not a user-management type (400)", "GET", "/api/audit/user-events", key="console_key", bearer=True, expect=400,
                query={**window, "event_type": "refund"}),
            req("Not a SUPER_ADMIN or no session (401/403)", "GET", "/api/audit/events", key="admin_key", expect=[401, 403], query=window),
        ),
        folder(
            "2. Platform events (platform key)",
            req("Platform events", "GET", "/api/platform/audit/events", key="platform_key", expect=[200, 401, 403], query=window,
                desc="Platform calls also need an operator bearer; see the 'platform operators' collection."),
        ),
        prerequest=["const iso = (d) => new Date(Date.now() + d * 86400000).toISOString();",
                    "pm.collectionVariables.set('audit_from', iso(-2)); pm.collectionVariables.set('audit_to', iso(1));"],
    )
