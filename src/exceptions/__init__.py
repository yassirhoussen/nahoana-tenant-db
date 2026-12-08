"""
Application exception classes, one module per area. Import them from here:

    from src.exceptions import TenantSettingsError, PaymentRejectedError
"""
from src.exceptions.email_exceptions import SenderUnavailableError
from src.exceptions.payment_exceptions import PaymentRejectedError
from src.exceptions.tenant_exceptions import (
    TenantContextError,
    TenantMismatchError,
    TenantNotSetError,
    TenantPrefixError,
    TenantSettingsError,
)

__all__ = [
    "PaymentRejectedError",
    "SenderUnavailableError",
    "TenantContextError",
    "TenantMismatchError",
    "TenantNotSetError",
    "TenantPrefixError",
    "TenantSettingsError",
]
