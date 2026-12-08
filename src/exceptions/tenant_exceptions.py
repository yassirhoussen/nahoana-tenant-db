"""Exceptions for tenant resolution, isolation and settings."""


class TenantContextError(RuntimeError):
    """Tenant data was accessed with no tenant resolved for the current request."""


class TenantNotSetError(TenantContextError):
    """A DAO for a tenant table was called with no tenant resolved (BaseDAO.require_tenant_id)."""


class TenantMismatchError(RuntimeError):
    """A record belonging to another tenant (or to no tenant) was read or written."""


class TenantIdError(ValueError):
    """A tenant_id is malformed or reserved (src/utils/tenant_ids.py)."""


class TenantSettingsError(ValueError):
    """A tenant setting is missing or invalid."""
