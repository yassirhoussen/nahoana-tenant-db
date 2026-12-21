"""
Who may call what (Phase 4 record 4.19): the minimum staff role per route,
enforced by check_api_key() for staff sessions. A route that isn't listed here
is refused (403 ROLE_FORBIDDEN): adding a route means classifying it, and
tests/test_route_roles.py fails when a registered route is missing or an entry
is stale. Tenant API keys (admin / ecom) are not governed by this table.

Roles: VIEWER < MANAGER < ADMIN < SUPER_ADMIN. Finer rules that depend on the
data (a VIEWER may only advance an order's status; below ADMIN a user reaches
only their own account; the dashboard hides revenue from a VIEWER) live in the
handlers, not here.

The assignments marked "to confirm" are the ones nahoana-tenant-admin has not
yet reviewed (open item in the Phase 4 record).
"""
from src.models.constants import UserRole

V, M, A, S = UserRole.VIEWER, UserRole.MANAGER, UserRole.ADMIN, UserRole.SUPER_ADMIN

# Routes the shared console's key alone may call (no staff session yet).
# GET /api/versions is open to every valid key (console, tenant admin, storefront) and is handled in check_api_key().
VERSIONS_ROUTE = ("GET", "/api/versions")

CONSOLE_PUBLIC_ROUTES = frozenset({
    ("POST", "/api/users/login"),
    ("POST", "/api/users/verify-otp"),
    ("POST", "/api/users/resend-otp"),
    ("POST", "/api/users/forgot-password"),
    ("POST", "/api/users/reset-password"),
    ("GET", "/api/users/password-rules"),
    ("GET", "/api/tenants/public/<slug>"),
})

# Console key + token, but an invalid or expired token is tolerated (logout is idempotent).
LOGOUT_ROUTE = ("POST", "/api/users/logout")

# Never reachable with a staff session (storefront / platform / infrastructure routes).
NON_STAFF_ROUTES = frozenset({
    ("GET", "/"),
    ("GET", "/api/health"), ("POST", "/api/health"), ("PUT", "/api/health"), ("DELETE", "/api/health"),
    ("POST", "/api/platform/setup-db"),
    ("GET", "/api/platform/audit/events"),
    ("GET", "/api/platform/tenants"),
    ("GET", "/api/platform/tenants/<tenant_id>"),
    ("POST", "/api/platform/tenants/<tenant_id>/suspend"),
    ("POST", "/api/platform/tenants/<tenant_id>/reactivate"),
    ("POST", "/api/platform/tenants/<tenant_id>/keys"),
    ("POST", "/api/platform/tenants/<tenant_id>/keys/<key_id>/revoke"),
    ("POST", "/api/platform/tenants/<tenant_id>/enter"),
    ("POST", "/api/platform/tenants/<tenant_id>/export"),
    ("POST", "/api/platform/tenants/<tenant_id>/offboard"),
    ("POST", "/api/platform/tenants/<tenant_id>/delete"),
    ("GET", "/static/<path:filename>"),
    ("GET", "/api/pay-link/<invoice_id>"),
    ("POST", "/api/pay-link/<invoice_id>/payments"),
    ("POST", "/api/pay-link/<invoice_id>/intent"),
    ("POST", "/api/notifications/inquiry"),
    ("GET", "/api/tracking/<order_id>"),
    ("GET", "/api/tracking/api/orders/<order_id>/tracking"),
})

# Routes the console-only key and public callers share with tenant keys but that staff may call
# at VIEWER level are listed in ROLE_TABLE below. Prefix rules apply when no exact entry exists.
PREFIX_ROLES = ()   # (method, prefix, role) rules for routes with no exact entry; every handler declares its own roles now

ROLE_TABLE = {}


def _add(role, *routes):
    for route in routes:
        method, rule = route.split(" ", 1)
        assert (method, rule) not in ROLE_TABLE, f"duplicate route entry: {route}"
        ROLE_TABLE[(method, rule)] = role


_add(V,
     "GET /api/categories/list", "GET /api/categories/id/<value>", "GET /api/categories/<field>/<value>",
     "GET /api/categories/list/category/<category_id>", "GET /api/categories/list/status/<value>",
     "GET /api/tenants/current", "GET /api/tenants/current/settings",
     "POST /api/users/update-password", "POST /api/users/token/refresh", "POST /api/users/logout",
     "GET /api/users/id/<value>", "PUT /api/users/update/<user_id>",  # own account only below ADMIN (user_logic)
     )

_add(M,
     "POST /api/categories/create", "POST /api/categories/bulk-create", "PUT /api/categories/bulk-update",
     "PUT /api/categories/bulk-upsert", "DELETE /api/categories/bulk-delete",
     "PUT /api/categories/update/<category_id>", "PUT /api/categories/update/<category_id>/status/<status>",
     # the POST twins of the PUT routes, for callers that can't send PUT (BaseHandler `paths`)
     "POST /api/categories/bulk-update", "POST /api/categories/bulk-upsert",
     "POST /api/categories/update/<category_id>", "POST /api/categories/update/<category_id>/status/<status>",
     "DELETE /api/categories/delete/<category_id>",
     )

_add(A,
     "GET /api/users/list", "POST /api/users/create", "POST /api/users/bulk-create", "PUT /api/users/bulk-update",
     "PUT /api/users/<user_id>/status", "PUT /api/users/<user_id>/mfa", "PUT /api/users/<user_id>/role",
     "PUT /api/users/<user_id>/grant-admin", "PUT /api/users/<user_id>/revoke-admin",
     "DELETE /api/users/<user_id>", "POST /api/users/<user_id>/unlock", "POST /api/users/<user_id>/revoke-sessions",
     )

_add(S, "GET /api/audit/events", "GET /api/audit/events/export")
_add(A, "GET /api/audit/user-events")


def min_role(method, rule):
    """The minimum role for a route, or None when it isn't classified (then it is refused)."""
    if (method, rule) in ROLE_TABLE:
        return ROLE_TABLE[(method, rule)]
    for prefix_method, prefix, role in PREFIX_ROLES:
        if method == prefix_method and rule and rule.startswith(prefix):
            return role
    return None
