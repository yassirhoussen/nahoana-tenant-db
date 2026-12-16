"""
Every route is classified (Phase 4 record 4.19, src/config/route_roles.py).

Offline. Run directly:

    python3 tests/test_route_roles.py

A staff session may only call a route that has a minimum role, so a new route
without an entry is refused (403 ROLE_FORBIDDEN) until it is classified. This
test fails when a registered route is missing from the table, when a table entry
no longer matches a registered route (stale), or when a route is listed twice.
"""
import os
import sys

sys.path.insert(0, ".")
# Handlers not yet ported are unmounted in the real manifest; these suites keep exercising them.
os.environ.setdefault("ROUTE_MANIFEST_PATH", "tests/route_manifest_full.json")
os.environ.update(
    ENVIRONMENT="production",
    AWS_REGION="ca-central-1",
    AWS_DEFAULT_REGION="ca-central-1",
    AWS_ACCESS_KEY_ID="testing",
    AWS_SECRET_ACCESS_KEY="testing",
    TABLE_PREFIX="nh_test_",
)

from quart_app import app  # noqa: E402
from src.config import route_roles as rr  # noqa: E402
from src.core.api.route_registry import RouteRegistry  # noqa: E402

METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


def registered():
    return {(m, RouteRegistry.normalize(r.rule)) for r in app.url_map.iter_rules() for m in r.methods if m in METHODS}


def declared_role(method, rule):
    """The minimum role an NhBlueprint route declares for itself (None for an old-style route)."""
    spec = RouteRegistry.spec_for(method, rule)
    return spec.role if spec is not None else None


def check_declared_roles_agree_with_the_table():
    """A route that declares its own role and is also in the hand table must say the same thing."""
    clashes = [(k, v, declared_role(*k)) for k, v in rr.ROLE_TABLE.items() if declared_role(*k) and declared_role(*k) != v]
    assert not clashes, f"routes whose declared role differs from route_roles.py: {clashes}"
    print("PASS declared roles agree with route_roles.py")


def check_every_route_classified():
    routes = registered()
    special = set(rr.CONSOLE_PUBLIC_ROUTES) | set(rr.NON_STAFF_ROUTES) | {rr.VERSIONS_ROUTE}
    unclassified = sorted(r for r in routes if r not in special and rr.min_role(*r) is None and not declared_role(*r))
    assert not unclassified, "routes with no minimum role (add them to src/config/route_roles.py):\n  " + \
        "\n  ".join(f"{m} {rule}" for m, rule in unclassified)

    stale = sorted(k for k in set(rr.ROLE_TABLE) | special if k not in routes)
    assert not stale, "entries that match no registered route:\n  " + "\n  ".join(f"{m} {rule}" for m, rule in stale)

    overlap = sorted(set(rr.ROLE_TABLE) & special)
    assert not overlap, f"routes both classified and marked public / non-staff: {overlap}"
    assert rr.LOGOUT_ROUTE in rr.ROLE_TABLE
    print(f"PASS every route classified ({len(routes)} routes, {len(rr.ROLE_TABLE)} with a minimum role, "
          f"{len(rr.CONSOLE_PUBLIC_ROUTES)} console-public, {len(rr.NON_STAFF_ROUTES)} never for staff)")


def check_table_shape():
    from src.models.constants import UserRole

    assert set(rr.ROLE_TABLE.values()) <= set(UserRole.ALL)
    # Everything that writes is at least MANAGER, except the own-account actions (the VIEWER order-status advance is declared
    # by the order handler, not in this table).
    viewer_writes = {k for k, v in rr.ROLE_TABLE.items() if v == UserRole.VIEWER and k[0] != "GET"}
    assert viewer_writes == {
        ("POST", "/api/users/update-password"), ("POST", "/api/users/token/refresh"), ("POST", "/api/users/logout"),
        ("PUT", "/api/users/update/<user_id>"),
    }, viewer_writes
    # Every user-management route other than own-account ones needs ADMIN.
    for (method, rule), role in rr.ROLE_TABLE.items():
        if rule.startswith("/api/users/") and (method, rule) not in viewer_writes and rule != "/api/users/id/<user_id>":
            assert role == UserRole.ADMIN, (method, rule, role)
    print("PASS table shape (VIEWER writes limited, user management is ADMIN)")


if __name__ == "__main__":
    check_every_route_classified()
    check_declared_roles_agree_with_the_table()
    check_table_shape()
    print("\nAll route role checks passed.")
