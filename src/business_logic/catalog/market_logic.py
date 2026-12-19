"""
Market rules that are not CRUD: which pickup dates a market offers, its live messages, and when its address needs
geocoding again. Moved out of the handler unchanged (src/handlers/market_management.py).
"""
import logging
from datetime import date, datetime, time, timedelta

from src.services.address_calc import geocode_address
from src.utils.tenant_time import tenant_now, tenant_today
from src.core.base_logic import BaseLogic
from src.business_logic.constants import ADDRESS_DIFF_FIELDS

logger = logging.getLogger(__name__)


class MarketLogic(BaseLogic):
    """Market rules that are not CRUD."""

    @classmethod
    def parse_date(cls, value):
        if not value:
            return None
        if isinstance(value, date):
            return value
        return datetime.fromisoformat(value).date()

    @classmethod
    def address_changed(cls, old_location, new_location):
        """True if any address field that affects geocoding differs (or either side is missing)."""
        if not old_location or not new_location:
            return True
        for field in ADDRESS_DIFF_FIELDS:
            if str(old_location.get(field) or "").strip().lower() != str(new_location.get(field) or "").strip().lower():
                return True
        return False

    @classmethod
    async def geocode_location(cls, location: dict) -> dict:
        """
        Geocode the location dict in place. Coordinates the caller sent are kept (geocode_source "payload"); otherwise
        Nominatim is asked ("nominatim"); a failure leaves the coordinates empty and never blocks the save.
        """
        if location.get("latitude") and location.get("longitude"):
            location.setdefault("geocode_source", "payload")
            return location
        try:
            lat, lon = await geocode_address(location)
            location["latitude"] = lat
            location["longitude"] = lon
            location["geocode_source"] = "nominatim"
        except Exception as geo_err:  # noqa: BLE001 - geocoding is best effort
            logger.error("Market geocoding failed (non-blocking): %s", geo_err)
            location["geocode_source"] = ""
        return location

    @classmethod
    async def resolve_location(cls, new_location: dict, old_location: dict = None) -> dict:
        """The location to store: geocoded when the address is new or changed, else the old coordinates carried forward."""
        new_location = dict(new_location or {})
        if old_location is None or cls.address_changed(old_location, new_location):
            return await cls.geocode_location(new_location)
        for key in ("latitude", "longitude", "geocode_source"):
            if new_location.get(key) in (None, ""):
                new_location[key] = old_location.get(key, "")
        return new_location

    @classmethod
    def is_past_cutoff(cls, target_date, cutoff_day, cutoff_hour):
        """cutoff_day uses Python weekday: Monday=0 ... Sunday=6."""
        if cutoff_day is None or cutoff_hour is None:
            return False
        now = tenant_now()          # the cutoff hour is the tenant's wall clock, whoever is ordering
        days_back = (target_date.weekday() - int(cutoff_day)) % 7
        cutoff_date = target_date - timedelta(days=days_back)
        return now > datetime.combine(cutoff_date, time(hour=int(cutoff_hour), minute=0))

    @classmethod
    def generate_available_dates(cls, market):
        start = cls.parse_date(market.start_date)
        end = cls.parse_date(market.end_date)
        if not start or not end:
            return []

        operation_days = set(int(day) for day in (market.operation_days or []))
        excluded = set()
        for entry in market.excluded_dates or []:
            excluded.add(entry.get("date") if isinstance(entry, dict) else entry)

        available = []
        current = start
        while current <= end:
            iso_date = current.isoformat()
            if (current.weekday() in operation_days and iso_date not in excluded
                    and not cls.is_past_cutoff(current, market.cutoff_day, market.cutoff_hour)):
                available.append({"date": iso_date, "label": market.name, "hours": market.hours, "type": "regular"})
            current += timedelta(days=1)

        for extra in market.extra_dates:
            extra_date = extra.date
            if not extra_date:
                continue
            target = cls.parse_date(extra_date)
            if (start <= target <= end and extra_date not in excluded
                    and not cls.is_past_cutoff(target, market.cutoff_day, market.cutoff_hour)):
                available.append({"date": extra_date, "label": extra.label or market.name,
                                  "hours": extra.hours or market.hours, "type": "extra"})

        return sorted({item["date"]: item for item in available}.values(), key=lambda x: x["date"])

    @classmethod
    def active_messages(cls, market):
        """The market's messages that are switched on and inside their start/end dates today."""
        today = tenant_today()
        live = []
        for msg in market.messages:
            if not msg.is_active:
                continue
            start, end = cls.parse_date(msg.start_date), cls.parse_date(msg.end_date)
            if (start and today < start) or (end and today > end):
                continue
            live.append(msg.to_dict())
        return live
