"""
Per-tenant limits so one tenant can't crowd out the others (Phase 6, owner answer 6.Q1).

- Requests: a fixed one-minute window per tenant and key scope (admin, ecom), counted in the
  `AuthAttempts` table (one atomic increment per request, rows expire by TTL). Over the limit: 429
  with `Retry-After`.
- Emails: a daily cap per tenant on customer and internal emails, and a separate one on staff sign-in
  emails (see EmailService.send_email).
- Address lookups: a daily cap per tenant on geocoding calls (Nominatim is shared by the whole platform).

Limits come from the tenant's `limits` settings, else the platform defaults in `config["LIMITS"]`.
The limiter fails open: if the counter can't be read, the request is allowed (and logged), because a
broken limiter must not take every tenant down.
"""
import logging

from src.dao.tenant.auth_attempt_dao import AuthAttemptDAO
from src.exceptions import RateLimited
from src.models.constants import ErrorCode
from src.services import metrics

logger = logging.getLogger(__name__)

MINUTE = 60
DAY = 24 * 60 * 60


def check_request(tenant, scope):
    """Count one request for `tenant` under `scope`; raises RateLimited when the minute's limit is passed."""
    limit = tenant.settings.limits.requests_per_minute(scope)
    if limit is None:
        return
    try:
        count = AuthAttemptDAO.hit(f"rate-{scope}", tenant.tenant_id, MINUTE)
    except Exception:
        logger.exception("[rate_limit_unavailable] tenant=%s scope=%s: request allowed", tenant.tenant_id, scope)
        return
    if count > limit:
        metrics.emit("RateLimited", tenant_id=tenant.tenant_id)
        if count == limit + 1:  # once per window, not once per refused request
            logger.warning("[rate_limited] tenant=%s scope=%s limit=%s/min", tenant.tenant_id, scope, limit)
        raise RateLimited("Too many requests", ErrorCode.RATE_LIMITED, retry_after=AuthAttemptDAO.retry_after(MINUTE))


def _daily_allowed(tenant, scope, cap):
    """Count one use of `scope` for `tenant` today; False once `cap` (None = no limit) is passed.
    Fails open if the counter can't be written."""
    if cap is None:
        return True
    try:
        count = AuthAttemptDAO.hit(scope, tenant.tenant_id, DAY)
    except Exception:
        logger.exception("[%s_unavailable] tenant=%s: allowed", scope, tenant.tenant_id)
        return True
    return count <= cap


def email_allowed(tenant):
    """Count one customer/internal email for `tenant`; False once its daily cap is passed."""
    return _daily_allowed(tenant, "email-day", tenant.settings.limits.emails_per_day_cap())


def staff_email_allowed(tenant):
    """Count one staff sign-in email (one-time code, reset code, set-password link); False past the daily cap."""
    return _daily_allowed(tenant, "staff-email-day", tenant.settings.limits.staff_emails_per_day_cap())


def geocode_allowed(tenant):
    """Count one address lookup for `tenant`; False once its daily lookups are used up."""
    return _daily_allowed(tenant, "geocode-day", tenant.settings.limits.geocodes_per_day_cap())
