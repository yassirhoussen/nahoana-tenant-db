"""Exceptions for tenant resolution, isolation and settings."""
from src.exceptions.request.request_exceptions import NhBaseException, Conflict, RuleViolation


class TenantContextError(RuntimeError):
    """Tenant data was accessed with no tenant resolved for the current request."""


class TenantNotSetError(TenantContextError):
    """A DAO for a tenant table was called with no tenant resolved (BaseDAO.require_tenant_id)."""


class TenantMismatchError(RuntimeError):
    """A record belonging to another tenant (or to no tenant) was read or written.

    Creating one is always reported (a critical log line and the `TenantMismatch` metric, Phase 6), however
    far up it is caught: any occurrence means isolation was about to break and pages the platform owner."""

    def __init__(self, *args):
        super().__init__(*args)
        from src.services.tenant_alert import report_mismatch  # deferred: that module imports the tenant context
        report_mismatch(str(self))


class TenantIdError(ValueError):
    """A tenant_id is malformed or reserved (src/utils/tenant_ids.py)."""


class TenantSettingsError(ValueError):
    """A tenant setting is missing or invalid."""


class TaxRegionError(RuleViolation, ValueError):
    """The tenant doesn't ship to the order's destination (no tax rate set for that region, or
    international shipping isn't enabled). A 422; also a ValueError so code that treats
    "address not serviceable" as a ValueError keeps working."""


class ExportFailedError(NhBaseException):
    """The offboarding export could not be written to the bucket; nothing about the tenant was changed."""
    status = 502


class TenantVersionConflict(Conflict):
    """The tenant was changed by someone else after it was read (its `config_version` moved). Nothing was written:
    read it again and re-apply the change."""

    def __init__(self, tenant_id):
        super().__init__(f"Tenant {tenant_id!r} changed while this was being applied: read it again and retry",
                         error_code="TENANT_VERSION_CONFLICT")  # == ErrorCode.TENANT_VERSION_CONFLICT
