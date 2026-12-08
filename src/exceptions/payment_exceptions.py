"""Exceptions for payment creation."""


class PaymentRejectedError(Exception):
    """Raised for business-rule payment rejections. Callers map status_code
    to the HTTP response (400 for input/outcome errors, 409 for conflicts)
    and add `.extra` (machine-readable fields) to the response body."""

    def __init__(self, message, status_code=400, **extra):
        super().__init__(message)
        self.status_code = status_code
        self.extra = extra
