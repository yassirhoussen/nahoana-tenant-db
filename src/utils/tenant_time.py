"""
The tenant's own clock (docs/TENANT_TIMEZONE_AND_UNITS_REQUEST.md).

A tenant runs its business in one time zone (`settings.locale.timezone`, an IANA name such as `Europe/Paris`). Every
decision that depends on "now" or "today" for that business (a market's ordering cutoff, "delivery date must not be in the
past", the day an order number carries, a day or hour bucket in a report) uses the tenant's clock, never the server's
and never the customer's: a customer in Vancouver ordering from a tenant in Paris is held to Paris time.

Dates and times the business writes or reads without an offset (`delivery_date`, a market's `cutoff_hour`, `start_date`)
are wall-clock values in the tenant's zone. Timestamps the server stamps (`created_at`, `payment_datetime`) are the
server's clock (UTC on Lambda); `to_tenant_local()` converts one of those into the tenant's wall clock.

Outside a request (no tenant in context: a script, a unit test) every function uses UTC.
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from src.utils.tenant_context import get_current_tenant_or_none

DEFAULT_ZONE = "UTC"


def tenant_zone() -> ZoneInfo:
    tenant = get_current_tenant_or_none()
    name = DEFAULT_ZONE
    if tenant is not None:
        name = getattr(getattr(tenant.settings, "locale", None), "timezone", None) or DEFAULT_ZONE
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - a bad stored name must not break an order: fall back to UTC
        return ZoneInfo(DEFAULT_ZONE)


def tenant_now() -> datetime:
    """The current wall-clock time in the tenant's zone, as a naive datetime (comparable with `delivery_date` and the like)."""
    return datetime.now(timezone.utc).astimezone(tenant_zone()).replace(tzinfo=None)


def tenant_today():
    return tenant_now().date()


def to_tenant_local(moment: datetime) -> datetime:
    """A server-stamped naive datetime (the server's local clock, UTC on Lambda) as the tenant's naive wall clock."""
    if moment.tzinfo is None:
        moment = moment.astimezone()          # a naive value is read as the server's local time
    return moment.astimezone(tenant_zone()).replace(tzinfo=None)
