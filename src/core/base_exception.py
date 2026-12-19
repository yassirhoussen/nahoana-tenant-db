"""
NhBaseException: the base of every exception that becomes an error response. Raise a subclass anywhere under a route and the
error mapper (src/core/api/error_mapper.py) turns it into the standard response, `{"message", "data": null,
"error_code"?, ...extra}`, with the exception's HTTP status; handlers need no try/except for them. (Named Nh... because
Python already has a builtin `BaseException`, which an `except` must still mean.)

The subclasses are grouped by what they are about, in `src/exceptions/`: `request/` (the generic refusals: NotFound,
Conflict, ValidationFailed, ...), `tenant/` (AuthError, UserRuleError, tenant context and settings), `sales/`
(PaymentRejectedError), `customer/`, `framework/` (declaration and registry errors). Import any of them from
`src.exceptions`.
"""


class NhBaseException(Exception):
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
