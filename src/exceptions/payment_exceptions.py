from src.exceptions.app_exceptions import AppError


class PaymentRejectedError(AppError):
    """Raised for business-rule payment rejections: 400 for input/outcome errors, 409 for conflicts. It is an
    AppError, so under a route it becomes the standard error response on its own, with `.extra` (machine-readable
    fields such as `code`) beside the message. `status_code` is kept for callers that map it themselves."""

    def __init__(self, message, status_code=400, **extra):
        super().__init__(message, status_code, None, **extra)

    @property
    def status_code(self):
        return self.status
