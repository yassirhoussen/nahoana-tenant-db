"""
The application's error hierarchy: raise one of these anywhere under a route and the error mapper
(src/core/api/error_mapper.py) turns it into the standard response, `{"message", "data": null,
"error_code"?, ...extra}` with the exception's HTTP status. Handlers need no try/except for them.

    raise NotFound("Category not found")
    raise Conflict("That email is taken", error_code=ErrorCode.EMAIL_TAKEN)
    raise RateLimited("Too many attempts", retry_after=60)        # also sets Retry-After

AuthError and UserRuleError (src/exceptions/auth_exceptions.py) are AppErrors too.
"""


class AppError(Exception):
    """
    An error that becomes an error response: `message`, HTTP `status`, an optional machine-readable
    `error_code` (ErrorCode) and extra keys for the response body (a key named `data` replaces the
    null `data`, e.g. a list of field errors).
    """
    status = 500

    def __init__(self, message, status=None, error_code=None, **extra):
        super().__init__(message)
        self.message = message
        self.status = self.status if status is None else status
        self.error_code = error_code
        self.extra = extra


class ValidationFailed(AppError):
    status = 400

    def __init__(self, message, error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class Forbidden(AppError):
    status = 403

    def __init__(self, message="Forbidden", error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class NotFound(AppError):
    status = 404

    def __init__(self, message="Not found", error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class Conflict(AppError):
    status = 409

    def __init__(self, message, error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class Gone(AppError):
    """The thing existed and is permanently gone (a sunset API version or a retired route)."""
    status = 410

    def __init__(self, message, error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class RuleViolation(AppError):
    """A business rule refused the request although it was well formed."""
    status = 422

    def __init__(self, message, error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class RateLimited(AppError):
    status = 429

    def __init__(self, message="Too many requests", error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class PreconditionFailed(AppError):
    """The record changed since the caller read it (`If-Match` no longer matches): 412, `data` carries the current version."""
    status = 412

    def __init__(self, message="The record was changed by someone else", error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)


class PreconditionRequired(AppError):
    """The route insists on `If-Match` and the request had none: 428."""
    status = 428

    def __init__(self, message="This change must say which version it is based on (If-Match)", error_code=None, **extra):
        super().__init__(message, None, error_code, **extra)
