from datetime import datetime
from src.models.address import Address
from src.models.base_model import BaseModel
from src.models.constants import MarketType, MarketStatus
from src.core.model_helpers.model_fields import parse_datetime, to_iso, typed_list


class MarketMessage(BaseModel):
    """A notice shown with a market (e.g. "closed for the long weekend") between start_date and end_date."""

    def __init__(
        self,
        message_id=None,
        title=None,
        body=None,
        type="info",  # info, warning, alert
        start_date=None,
        end_date=None,
        target_dates=None,
        is_active=True,
        created_at=None,
        updated_at=None,
    ):
        self.message_id = message_id or self.generate_object_id()
        self.title = title
        self.body = body
        self.type = type
        self.start_date = start_date      # ISO date string, optional
        self.end_date = end_date          # ISO date string, optional
        self.target_dates = target_dates or []  # ISO date strings
        self.is_active = is_active
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()

    def to_dict(self):
        return {
            "message_id": self.message_id,
            "title": self.title,
            "body": self.body,
            "type": self.type,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "target_dates": self.target_dates,
            "is_active": self.is_active,
            "created_at": to_iso(self.created_at),
            "updated_at": to_iso(self.updated_at),
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            message_id=data.get("message_id"),
            title=data.get("title"),
            body=data.get("body"),
            type=data.get("type", "info"),
            start_date=data.get("start_date"),
            end_date=data.get("end_date"),
            target_dates=data.get("target_dates") or [],
            is_active=data.get("is_active", True),
            created_at=parse_datetime(data.get("created_at")),
            updated_at=parse_datetime(data.get("updated_at")),
        )


class MarketExtraDate:
    """A one-off market day outside the regular operation_days, with its own label and hours if set."""

    def __init__(self, date=None, label=None, hours=None):
        self.date = date      # ISO date string
        self.label = label    # falls back to the market name
        self.hours = hours    # falls back to the market hours

    def to_dict(self):
        return {"date": self.date, "label": self.label, "hours": self.hours}

    @classmethod
    def from_dict(cls, data):
        return cls(date=data.get("date"), label=data.get("label"), hours=data.get("hours"))


class MarketDayHours:
    """One weekday of a market's opening hours: a day number (Monday=0 ... Sunday=6) and either `closed` or an open and close time."""

    def __init__(self, day=None, closed=False, open_time=None, close_time=None):
        self.day = day
        self.closed = bool(closed)
        self.open_time = None if closed else open_time      # "HH:MM", 24-hour, in the tenant's time zone
        self.close_time = None if closed else close_time

    def to_dict(self):
        return {"day": self.day, "closed": self.closed, "open": self.open_time, "close": self.close_time}

    @classmethod
    def from_dict(cls, data):
        return cls(day=int(data["day"]) if data.get("day") is not None else None, closed=data.get("closed", False),
                   open_time=data.get("open"), close_time=data.get("close"))


class Market(BaseModel):
    base_table_name = "Markets"
    key_schema = [{"AttributeName": "market_id", "KeyType": "HASH"}]
    attribute_definitions = [{"AttributeName": "market_id", "AttributeType": "S"}]

    def __init__(
        self,
        market_id: str = None,
        name: str = None,
        status: str = MarketStatus.ACTIVE,
        start_date: str = None,
        end_date: str = None,
        operation_days: list = None,  # [6] Saturday, [0] Monday (Python weekday numbers)
        hours: str = None,
        cutoff_day: int = None,
        cutoff_hour: int = None,
        location=None,
        extra_dates=None,
        excluded_dates: list = None,
        created_at=None,
        updated_at=None,
        market_type: str = MarketType.SEASONAL,
        notes: list = None,
        messages=None,
        weekly_hours=None,
    ):
        # Owning tenant: always the request's tenant, never a payload value.
        # Set once; see BaseModel.current_tenant_id() / __setattr__.
        self.tenant_id = self.current_tenant_id()
        self.market_id = market_id or self.generate_object_id()
        self.name = name
        self.status = status or MarketStatus.ACTIVE
        self.start_date = start_date
        self.end_date = end_date
        self.operation_days = operation_days or []   # weekday numbers
        self.hours = hours                           # display text, e.g. "7:30am – 1:00pm"
        self.cutoff_day = cutoff_day
        self.cutoff_hour = cutoff_hour
        self.location = location                     # Address (see setter)
        self.extra_dates = extra_dates               # [MarketExtraDate] (see setter)
        self.excluded_dates = excluded_dates or []   # ISO date strings
        self.market_type = market_type or MarketType.SEASONAL
        self.notes = notes or []                     # strings
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()
        self.messages = messages                     # [MarketMessage] (see setter)
        self.weekly_hours = weekly_hours             # [MarketDayHours]: set only through PUT /<id>/hours (see setter)

    # The update handler assigns request values with setattr(), so the typed
    # fields convert on every assignment, not only in __init__/from_dict.
    @property
    def location(self):
        return self._location

    @location.setter
    def location(self, value):
        self._location = Address.from_dict(value) if isinstance(value, dict) and value else (value or None)

    @property
    def extra_dates(self):
        return self._extra_dates

    @extra_dates.setter
    def extra_dates(self, value):
        self._extra_dates = typed_list(MarketExtraDate, value)

    @property
    def messages(self):
        return self._messages

    @messages.setter
    def messages(self, value):
        self._messages = typed_list(MarketMessage, value)

    @property
    def weekly_hours(self):
        return self._weekly_hours

    @weekly_hours.setter
    def weekly_hours(self, value):
        self._weekly_hours = typed_list(MarketDayHours, value)

    def to_dict(self):
        return {
            "market_id": self.market_id,
            "tenant_id": self.tenant_id,
            "name": self.name,
            "status": self.status,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "operation_days": self.operation_days,
            "hours": self.hours,
            "cutoff_day": self.cutoff_day,
            "cutoff_hour": self.cutoff_hour,
            "location": self.location.to_dict() if self.location else {},
            "extra_dates": [d.to_dict() for d in self.extra_dates],
            "excluded_dates": self.excluded_dates,
            "market_type": self.market_type,
            "notes": self.notes,
            "messages": [m.to_dict() for m in self.messages],
            "weekly_hours": [h.to_dict() for h in self.weekly_hours],
            "created_at": to_iso(self.created_at),
            "updated_at": to_iso(self.updated_at),
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            market_id=data.get("market_id"),
            name=data.get("name"),
            status=data.get("status", MarketStatus.ACTIVE),
            start_date=data.get("start_date"),
            end_date=data.get("end_date"),
            operation_days=data.get("operation_days") or [],
            hours=data.get("hours"),
            cutoff_day=data.get("cutoff_day"),
            cutoff_hour=data.get("cutoff_hour"),
            location=data.get("location"),
            extra_dates=data.get("extra_dates") or [],
            excluded_dates=data.get("excluded_dates") or [],
            created_at=parse_datetime(data.get("created_at")),
            updated_at=parse_datetime(data.get("updated_at")),
            market_type=data.get("market_type", MarketType.SEASONAL),
            notes=data.get("notes") or [],
            messages=data.get("messages") or [],
            weekly_hours=data.get("weekly_hours") or [],
        )
