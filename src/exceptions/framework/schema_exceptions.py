"""Exceptions for request/response schemas and handler declarations."""


class FieldValueError(ValueError):
    """A value does not fit its schema field. `code` is a FieldCode value; `str(e)` is the message."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class HandlerDeclarationError(Exception):
    """A BaseHandler subclass is declared incompletely or inconsistently (found when the class is defined)."""
