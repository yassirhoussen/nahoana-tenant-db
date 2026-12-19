"""Exceptions for staff authentication, sessions and user rules (Phase 4)."""
from src.exceptions.request.request_exceptions import NhBaseException


class AuthError(NhBaseException):
    """
    A staff-auth refusal that becomes an error response: `message`, HTTP
    `status`, an optional machine-readable `error_code` (ErrorCode) and extra
    keys for the response (e.g. retry_after).
    """

    def __init__(self, message, status=401, error_code=None, **extra):
        super().__init__(message, status, error_code, **extra)


class UserRuleError(AuthError):
    """A user-management rule was broken (rank, last admin, taken email, weak password, ...)."""

    def __init__(self, message, status=400, error_code=None, **extra):
        super().__init__(message, status, error_code, **extra)
