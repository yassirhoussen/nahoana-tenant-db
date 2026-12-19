"""
A market's opening hours per weekday (`Market.weekly_hours`), set with `PUT /api/markets/<id>/hours` and read with `GET`.

Different from `Market.hours` (a display sentence such as "7:30am - 1:00pm") and from `operation_days` (which dates a market runs):
these are machine-readable times a screen, a reminder digest or an order-placement rule can compute with. Times are 24-hour `HH:MM`
in the tenant's time zone; a day that closes after midnight is two entries (this day to 23:59, the next day from 00:00).
`weekly_hours` is replaced as a whole by the PUT: send the seven days, or only the days that differ from "no hours set" (a day with no
entry has no hours, which `open_now` treats as closed).
"""

from src.exceptions import ValidationFailed
from src.models.catalog.market import MarketDayHours
from src.utils.tenant_time import tenant_now, tenant_zone
from src.core.base_logic import BaseLogic
from src.business_logic.patterns import _TIME


class MarketHours(BaseLogic):
    """A market's opening hours per weekday (`Market.weekly_hours`), set with `PUT /api/markets/<id>/hours` and read with `GET`."""

    @classmethod
    def parse(cls, entries) -> list:
        """The typed days from a request's `weekly_hours`, checked: a day once, a closed day has no times, an open day has both and closes after it opens."""
        days, seen = [], set()
        for entry in entries or []:
            day = MarketDayHours(day=entry["day"], closed=bool(entry.get("closed")), open_time=entry.get("open"), close_time=entry.get("close"))
            if day.day in seen:
                raise ValidationFailed(f"day {day.day} is listed twice")
            seen.add(day.day)
            if entry.get("closed"):
                if entry.get("open") or entry.get("close"):
                    raise ValidationFailed(f"day {day.day} is closed: send no open or close time")
            else:
                for label, value in (("open", entry.get("open")), ("close", entry.get("close"))):
                    if not value or not _TIME.match(value):
                        raise ValidationFailed(f"day {day.day}: {label} must be a time as HH:MM (24-hour)")
                if entry["close"] <= entry["open"]:
                    raise ValidationFailed(f"day {day.day}: close must be after open (a day that runs past midnight is two entries)")
            days.append(day)
        return sorted(days, key=lambda d: d.day)

    @classmethod
    def open_now(cls, market, moment=None) -> bool:
        """Whether the market's hours say it is open at `moment` (default now), in the tenant's time zone. No hours for that weekday means closed."""
        local = moment.astimezone(tenant_zone()) if moment else tenant_now()
        today = next((d for d in market.weekly_hours if d.day == local.weekday()), None)
        if today is None or today.closed:
            return False
        return today.open_time <= local.strftime("%H:%M") < today.close_time

    @classmethod
    def view(cls, market) -> dict:
        return {"market_id": market.market_id, "name": market.name, "timezone": str(tenant_zone()),
                "weekly_hours": [d.to_dict() for d in market.weekly_hours], "open_now": cls.open_now(market)}
