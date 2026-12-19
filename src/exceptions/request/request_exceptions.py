"""
The generic refusals: raise one anywhere under a route and the error mapper answers with its status.

    raise NotFound("Category not found")
    raise Conflict("That email is taken", error_code=ErrorCode.EMAIL_TAKEN)
    raise RateLimited("Too many attempts", retry_after=60)        # also sets Retry-After

AuthError and UserRuleError (src/exceptions/tenant/auth_exceptions.py) are NhBaseExceptions too.
"""
from src.core.base_exception import NhBaseException


class ValidationFailed(NhBaseException):
    status = 400

    def __init__(self, message, error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class Forbidden(NhBaseException):
    status = 403

    def __init__(self, message="Forbidden", error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class NotFound(NhBaseException):
    status = 404

    def __init__(self, message="Not found", error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class Conflict(NhBaseException):
    status = 409

    def __init__(self, message, error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class Gone(NhBaseException):
    """The thing existed and is permanently gone (a sunset API version or a retired route)."""
    status = 410

    def __init__(self, message, error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class RuleViolation(NhBaseException):
    """A business rule refused the request although it was well formed."""
    status = 422

    def __init__(self, message, error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class RateLimited(NhBaseException):
    status = 429

    def __init__(self, message="Too many requests", error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class PreconditionFailed(NhBaseException):
    """The record changed since the caller read it (`If-Match` no longer matches): 412, `data` carries the current version."""
    status = 412

    def __init__(self, message="The record was changed by someone else", error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class PreconditionRequired(NhBaseException):
    """The route insists on `If-Match` and the request had none: 428."""
    status = 428

    def __init__(self, message="This change must say which version it is based on (If-Match)", error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)
