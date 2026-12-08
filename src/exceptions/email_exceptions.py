"""Exceptions for sending email."""


class SenderUnavailableError(Exception):
    """The current tenant has no sender it may use (Phase 2 record, 2.2 / 2.D3)."""
