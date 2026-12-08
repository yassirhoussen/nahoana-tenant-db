"""
Per-request tenant context (docs/MULTI_TENANCY_ROADMAP.md, Phase 1).

Every request resolves to exactly one tenant in check_api_key() (quart_app.py),
which stores it here. Everything that touches tenant data reads it from here:
table-name resolution (BaseModel.get_table_name) and the record-level
tenant_id stamp and check (src/services/dynamodb_service.py).

Fail closed: get_current_tenant() raises when no tenant is set, so code that
reaches tenant data without an authenticated tenant errors instead of falling
back to some default tables.

The value lives in a ContextVar. Each request runs in its own asyncio task,
and tasks started with asyncio.create_task copy the context at creation, so a
fire-and-forget task inherits the tenant of the request that started it.
check_api_key() also clears it at the start of every request so nothing can
carry over between requests in the same Lambda container.
"""
from contextlib import contextmanager
from contextvars import ContextVar


class TenantContextError(RuntimeError):
    """Tenant data was accessed with no tenant resolved for the current request."""


class TenantMismatchError(RuntimeError):
    """A record belonging to another tenant (or to no tenant) was read."""


_current_tenant: ContextVar = ContextVar("current_tenant", default=None)


def get_current_tenant():
    """Return the current Tenant. Raises TenantContextError if none is set."""
    tenant = _current_tenant.get()
    if tenant is None:
        raise TenantContextError(
            "No tenant in context: tenant data can only be accessed from an "
            "authenticated request or inside tenant_scope()."
        )
    return tenant


def get_current_tenant_or_none():
    """The current Tenant, or None. For logging only; never for data access."""
    return _current_tenant.get()


def set_current_tenant(tenant):
    """Set the tenant for the current context. Returns a token for reset_current_tenant()."""
    return _current_tenant.set(tenant)


def reset_current_tenant(token):
    _current_tenant.reset(token)


def clear_current_tenant():
    _current_tenant.set(None)


@contextmanager
def tenant_scope(tenant):
    """
    Run a block as `tenant`, for scripts and tests:

        with tenant_scope(TenantDAO.get("acme")):
            OrderDAO.scan()
    """
    if tenant is None:
        raise TenantContextError("tenant_scope() needs a tenant, got None")
    token = _current_tenant.set(tenant)
    try:
        yield tenant
    finally:
        _current_tenant.reset(token)
