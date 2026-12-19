"""
Caller: who is making the current request, as one typed value.

Why it exists. A request can come from five different kinds of caller: a signed-in staff user (with a role), the
tenant's admin API key (a script), the storefront's API key, the platform operator's key, or the shared console
before anyone has signed in. `check_api_key()` (quart_app.py) works out which, and leaves it on Quart's `g` as loose
strings (`g.api_scope`, `g.role`, `g.user`). Handlers used to read those strings themselves, so the same test
(`g.get("api_scope") == "admin"`) was repeated in every handler, spelled slightly differently, and a typo or a
forgotten branch meant a check that quietly did nothing. `Caller` turns them into one object with named questions, so
a handler asks what it means ("may this caller act as an administrator?") instead of how it is stored.

Use it, never `g`, in handlers and business logic:

    caller = Caller.current()
    caller.kind            STAFF (a signed-in staff user), TENANT_ADMIN_KEY, ECOM_KEY (the storefront), PLATFORM_KEY,
                           CONSOLE_PUBLIC (the console key before sign-in) or NONE
    caller.acts_as_admin   a staff user or the tenant's admin key (what `api_scope == "admin"` used to mean)
    caller.is_staff        a signed-in staff user (not the admin key)
    caller.is_storefront   the storefront key
    caller.role / .user    the staff user's role and record (None for a key)
    caller.at_least(role)  staff role comparison (a key is never "at least" a role)
    caller.scope           the legacy scope string ("admin", "ecom", "platform", "console_public", None)

What it is not.
  - Not authorization by itself. The route table (route_roles.py / the route's `role=`) and `check_api_key()` already
    decided whether this caller may reach the route at all; `Caller` is for the finer rules inside a handler (only an
    administrator may set an order's status on create; a storefront caller needs the order's token).
  - Not a link token. An order-view or pay-link token is a credential the *storefront key presents*, checked per order or
    invoice by `order_access_allowed()` / `validate_pay_link_token()`, which say which credential matched. Those two
    functions take a `Caller` (a legacy scope string still works).
  - Not a place for new global state: it only reads what `check_api_key()` set, and is `NONE` outside a request.

See docs/HOWTO/HOWTO_CREATE_HANDLER.md, "Who is calling".
"""
from dataclasses import dataclass
from typing import Any, Optional
from src.business_logic.tenant.user_logic import UserLogic



class CallerKind:
    STAFF = "STAFF"
    TENANT_ADMIN_KEY = "TENANT_ADMIN_KEY"
    ECOM_KEY = "ECOM_KEY"
    PLATFORM_KEY = "PLATFORM_KEY"
    CONSOLE_PUBLIC = "CONSOLE_PUBLIC"
    NONE = "NONE"


_FROM_SCOPE = {"admin": CallerKind.TENANT_ADMIN_KEY, "ecom": CallerKind.ECOM_KEY, "platform": CallerKind.PLATFORM_KEY,
               "console_public": CallerKind.CONSOLE_PUBLIC}
_TO_SCOPE = {CallerKind.STAFF: "admin", CallerKind.TENANT_ADMIN_KEY: "admin", CallerKind.ECOM_KEY: "ecom",
             CallerKind.PLATFORM_KEY: "platform", CallerKind.CONSOLE_PUBLIC: "console_public"}


@dataclass(frozen=True)
class Caller:
    kind: str = CallerKind.NONE
    role: Optional[str] = None
    user: Any = None

    @classmethod
    def current(cls) -> "Caller":
        """The caller of the current request (NONE outside one, or before `check_api_key` ran)."""
        try:
            from quart import g, has_request_context
        except ImportError:  # pragma: no cover
            return cls()
        if not has_request_context():
            return cls()
        user = g.get("user")
        if user is not None:
            return cls(CallerKind.STAFF, g.get("role") or user.role, user)
        return cls(_FROM_SCOPE.get(g.get("api_scope"), CallerKind.NONE))

    @classmethod
    def of_scope(cls, scope) -> "Caller":
        """A Caller for a legacy scope string (tests, code that only has the string)."""
        return cls(_FROM_SCOPE.get(scope, CallerKind.NONE))

    @property
    def scope(self) -> Optional[str]:
        return _TO_SCOPE.get(self.kind)

    @property
    def acts_as_admin(self) -> bool:
        return self.kind in (CallerKind.STAFF, CallerKind.TENANT_ADMIN_KEY)

    @property
    def actor_id(self) -> str:
        """Who to record for a write: the staff user's id, else a marker for a call with the tenant admin key."""
        return getattr(self.user, "user_id", None) or "api-key"

    @property
    def is_staff(self) -> bool:
        return self.kind == CallerKind.STAFF

    @property
    def is_storefront(self) -> bool:
        return self.kind == CallerKind.ECOM_KEY

    def at_least(self, role: str) -> bool:
        return self.is_staff and UserLogic.rank(self.role) >= UserLogic.rank(role)


def scope_of(caller_or_scope) -> Optional[str]:
    """The legacy scope string of a Caller, or the string itself."""
    return caller_or_scope.scope if isinstance(caller_or_scope, Caller) else caller_or_scope
