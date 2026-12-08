from datetime import datetime
from src.models.base_model import BaseModel
from src.models.constants import MarketType, MarketStatus
from src.utils.utils import dt_to_iso


class MarketMessage(BaseModel):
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
        self.start_date = start_date
        self.end_date = end_date
        self.target_dates = target_dates or []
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
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(**data)


class Market(BaseModel):
    base_table_name = "Markets"
    key_schema = [{"AttributeName": "market_id", "KeyType": "HASH"}]
    attribute_definitions = [{"AttributeName": "market_id", "AttributeType": "S"}]

    def __init__(
        self,
        market_id=None,
        name=None,
        status=MarketStatus.ACTIVE,
        start_date=None,
        end_date=None,
        operation_days=None,  # [6] Saturday, [0] Sunday
        hours=None,
        cutoff_day=None,
        cutoff_hour=None,
        location=None,
        extra_dates=None,
        excluded_dates=None,
        created_at=None,
        updated_at=None,
        market_type=MarketType.SEASONAL,
        notes=None,
        messages=None,
    ):
        # Owning tenant: always the request's tenant, never a payload value.
        # Set once; see BaseModel.current_tenant_id() / __setattr__.
        self.tenant_id = self.current_tenant_id()
        self.market_id = market_id or self.generate_object_id()
        self.name = name
        self.status = status or MarketStatus.ACTIVE
        self.start_date = start_date
        self.end_date = end_date
        self.operation_days = operation_days or []
        self.hours = hours
        self.cutoff_day = cutoff_day
        self.cutoff_hour = cutoff_hour
        self.location = location or {}  # Assume it's already an Address object or None
        self.extra_dates = extra_dates or []
        self.excluded_dates = excluded_dates or []
        self.market_type = market_type or MarketType.SEASONAL
        self.notes = notes or []
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()
        self.messages = [
            MarketMessage.from_dict(m) if isinstance(m, dict) else m
            for m in (messages or [])
        ]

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
            "location": self.location.to_dict() if hasattr(self.location, "to_dict") else (self.location or {}),
            "extra_dates": self.extra_dates,
            "excluded_dates": self.excluded_dates,
            "market_type": self.market_type,
            "notes": self.notes,
            "messages": [m.to_dict() for m in self.messages],
            "created_at": dt_to_iso(self.created_at),
            "updated_at": dt_to_iso(self.updated_at),
        }

    @classmethod
    def from_dict(cls, data):
        return super().from_dict(data)
