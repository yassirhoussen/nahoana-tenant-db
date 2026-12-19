"""
The tenant's own clock (docs/TENANT_TIMEZONE_AND_UNITS_REQUEST.md). No database: the clock is frozen and the tenant
context set directly.

    python3 tests/test_tenant_time.py

A tenant in Paris and a tenant in Los Angeles, one instant: the cutoff, the "not in the past" delivery rule and the date in an
order number follow the tenant's zone, never the server's and never the customer's.
"""
import os
import sys
from datetime import date, datetime, timezone

sys.path.insert(0, ".")
os.environ.setdefault("ROUTE_MANIFEST_PATH", "tests/route_manifest_full.json")
os.environ.update(AWS_REGION="ca-central-1", AWS_DEFAULT_REGION="ca-central-1", AWS_ACCESS_KEY_ID="testing",
                  AWS_SECRET_ACCESS_KEY="testing", TABLE_PREFIX="nh_test_")

from src.business_logic.catalog.market_logic import MarketLogic  # noqa: E402
from src.business_logic.sales.order_logic import OrderLogic  # noqa: E402
from src.models.tenant.tenant import Tenant  # noqa: E402
from src.models.tenant.tenant_settings import TenantSettings  # noqa: E402
from src.utils import tenant_time, utils  # noqa: E402
from src.utils.tenant_context import tenant_scope  # noqa: E402

# 2027-01-15 07:30 UTC: Friday 08:30 in Paris, Thursday 23:30 in Los Angeles.
INSTANT = datetime(2027, 1, 15, 7, 30, tzinfo=timezone.utc)


class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return INSTANT if tz is None else INSTANT.astimezone(tz)


tenant_time.datetime = FrozenDatetime


def tenant(zone):
    settings = TenantSettings()
    settings.locale.timezone = zone
    return Tenant(tenant_id="t-" + zone.split("/")[-1].lower(), name=zone, settings=settings)


def check_clock():
    with tenant_scope(tenant("Europe/Paris")):
        assert tenant_time.tenant_now() == datetime(2027, 1, 15, 8, 30) and tenant_time.tenant_today() == date(2027, 1, 15)
    with tenant_scope(tenant("America/Los_Angeles")):
        assert tenant_time.tenant_now() == datetime(2027, 1, 14, 23, 30) and tenant_time.tenant_today() == date(2027, 1, 14)
    assert tenant_time.tenant_now() == datetime(2027, 1, 15, 7, 30), "no tenant: UTC"
    with tenant_scope(tenant("Europe/Paris")):
        local = tenant_time.to_tenant_local(datetime(2027, 1, 15, 7, 30, tzinfo=timezone.utc))
        assert local == datetime(2027, 1, 15, 8, 30), "a server timestamp as the tenant's wall clock"
    print("PASS clock: Paris and Los Angeles at one instant, UTC outside a request")


def check_cutoff():
    """Cutoff Friday 08:00 for Friday's market: past in Paris (08:30), not yet in Los Angeles (Thursday 23:30)."""
    friday = date(2027, 1, 15)
    with tenant_scope(tenant("Europe/Paris")):
        assert MarketLogic.is_past_cutoff(friday, cutoff_day=4, cutoff_hour=8) is True
    with tenant_scope(tenant("America/Los_Angeles")):
        assert MarketLogic.is_past_cutoff(friday, cutoff_day=4, cutoff_hour=8) is False
    print("PASS cutoff follows the tenant's zone, not the customer's")


def check_delivery_date_and_number():
    with tenant_scope(tenant("Europe/Paris")):
        try:
            OrderLogic.validate_delivery_date("2027-01-15T08:00:00")
            raise AssertionError("08:00 Paris is already past at 08:30 Paris")
        except ValueError:
            pass
        assert OrderLogic.validate_delivery_date("2027-01-15T09:00:00")
        assert utils.generate_human_number("SV").startswith("SV-270115-")
    with tenant_scope(tenant("America/Los_Angeles")):
        assert OrderLogic.validate_delivery_date("2027-01-15T08:00:00"), "Friday 08:00 is still ahead in Los Angeles"
        assert utils.generate_human_number("SV").startswith("SV-270114-"), "the order number carries the tenant's day"
    print("PASS delivery date rule and order-number day follow the tenant's zone")


if __name__ == "__main__":
    check_clock()
    check_cutoff()
    check_delivery_date_and_number()
    print("\nAll tenant time checks passed.")
