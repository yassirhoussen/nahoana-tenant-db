"""
`Caller` (src/core/security/caller.py): one typed answer to "who is calling", replacing `g.get("api_scope")` / `g.get("role")`.
Offline, no AWS:

    python3 tests/test_caller.py
"""
import asyncio
import sys

sys.path.insert(0, ".")

from quart import Quart, g  # noqa: E402

from src.models.constants import UserRole  # noqa: E402
from src.core.security.caller import Caller, CallerKind, scope_of  # noqa: E402


class User:
    def __init__(self, role):
        self.role, self.user_id = role, "u1"


def current(**state):
    async def run():
        async with Quart(__name__).test_request_context("/"):
            for key, value in state.items():
                setattr(g, key, value)
            return Caller.current()
    return asyncio.run(run())


def check_kinds():
    assert Caller.current().kind == CallerKind.NONE, "outside a request"
    assert current(api_scope=None).kind == CallerKind.NONE
    admin_key = current(api_scope="admin")
    assert admin_key.kind == CallerKind.TENANT_ADMIN_KEY and admin_key.acts_as_admin and not admin_key.is_staff and admin_key.scope == "admin"
    assert admin_key.role is None and not admin_key.at_least(UserRole.VIEWER), "a key has no role"
    shop = current(api_scope="ecom")
    assert shop.kind == CallerKind.ECOM_KEY and shop.is_storefront and not shop.acts_as_admin and shop.scope == "ecom"
    assert current(api_scope="platform").kind == CallerKind.PLATFORM_KEY
    assert current(api_scope="console_public").kind == CallerKind.CONSOLE_PUBLIC and not current(api_scope="console_public").acts_as_admin
    staff = current(api_scope="admin", user=User(UserRole.MANAGER), role=UserRole.MANAGER)
    assert staff.kind == CallerKind.STAFF and staff.is_staff and staff.acts_as_admin and staff.role == UserRole.MANAGER and staff.scope == "admin"
    assert staff.at_least(UserRole.VIEWER) and staff.at_least(UserRole.MANAGER) and not staff.at_least(UserRole.ADMIN)
    print("PASS kinds: admin key, storefront key, platform, console, staff with role comparison")


def check_scope_strings():
    assert scope_of(Caller.of_scope("ecom")) == "ecom" and scope_of("ecom") == "ecom" and scope_of(None) is None
    assert Caller.of_scope("admin").acts_as_admin and Caller.of_scope("bogus").kind == CallerKind.NONE
    print("PASS legacy scope strings still accepted by the token checks")


if __name__ == "__main__":
    check_kinds()
    check_scope_strings()
    print("\nAll caller checks passed.")
