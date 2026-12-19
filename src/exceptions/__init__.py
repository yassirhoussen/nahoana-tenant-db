"""
Application exception classes, grouped by area (request/, tenant/, sales/, customer/, framework/); the base class is
`NhBaseException` in src/core/base_exception.py. Import any of them from here:

    from src.exceptions import TenantSettingsError, PaymentRejectedError
"""
from src.core.base_exception import NhBaseException
from src.exceptions.request.request_exceptions import (
    Conflict,
    Forbidden,
    Gone,
    NotFound,
    PreconditionFailed,
    PreconditionRequired,
    RateLimited,
    RuleViolation,
    ValidationFailed,
)
from src.exceptions.tenant.auth_exceptions import AuthError, UserRuleError
from src.exceptions.customer.email_exceptions import SenderUnavailableError
from src.exceptions.sales.payment_exceptions import PaymentRejectedError
from src.exceptions.framework.registry_exceptions import RouteManifestError
from src.exceptions.framework.schema_exceptions import FieldValueError, HandlerDeclarationError
from src.exceptions.tenant.tenant_exceptions import (
    TenantContextError,
    TenantMismatchError,
    TenantNotSetError,
    TenantIdError,
    TenantSettingsError,
    TaxRegionError,
    ExportFailedError,
    TenantVersionConflict,
)

__all__ = [
    "NhBaseException",
    "Conflict",
    "Forbidden",
    "Gone",
    "NotFound",
    "PreconditionFailed",
    "PreconditionRequired",
    "RateLimited",
    "RuleViolation",
    "ValidationFailed",
    "AuthError",
    "UserRuleError",
    "TenantVersionConflict",
    "PaymentRejectedError",
    "RouteManifestError",
    "FieldValueError",
    "HandlerDeclarationError",
    "SenderUnavailableError",
    "TenantContextError",
    "TenantMismatchError",
    "TenantNotSetError",
    "TenantIdError",
    "TenantSettingsError",
    "TaxRegionError",
    "ExportFailedError",
]
