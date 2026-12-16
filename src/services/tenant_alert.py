"""The critical report for a tenant mismatch (see TenantMismatchError). Kept apart so the exception can import it lazily."""
import logging

logger = logging.getLogger("tenant_mismatch")


def report_mismatch(message):
    """Critical log line plus the TenantMismatch metric. Never raises."""
    try:
        from src.services import metrics
        logger.critical("[tenant_mismatch] %s", message)
        metrics.emit("TenantMismatch")
    except Exception:
        pass
