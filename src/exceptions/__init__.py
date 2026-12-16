"""
Application exception classes, one module per area. Import them from here:

    from src.exceptions import TenantSettingsError, PaymentRejectedError
"""
from src.exceptions.app_exceptions import (
    AppError,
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
from src.exceptions.auth_exceptions import AuthError, UserRuleError
from src.exceptions.email_exceptions import SenderUnavailableError
from src.exceptions.payment_exceptions import PaymentRejectedError
from src.exceptions.registry_exceptions import RouteManifestError
from src.exceptions.schema_exceptions import FieldValueError, HandlerDeclarationError
from src.exceptions.tenant_exceptions import (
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
    "AppError",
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
