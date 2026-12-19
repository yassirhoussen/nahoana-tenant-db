from datetime import datetime

from src.models.base_model import BaseModel
from src.utils import utils
from src.utils.utils import safe_int


class WaitlistStatus:
    WAITING = "waiting"
    NOTIFIED = "notified"
    ALL = (WAITING, NOTIFIED)


class WaitlistEntry(BaseModel):
    """
    A customer asking to be told when a sold-out item (or one of its options) is back (feature `waitlist`). One row per
    (item, option, email): joining twice updates the quantity instead of adding a second row. `notified` is final: the customer
    got one restock email; to be told again they join again.
    """

    base_table_name = "Waitlist"
    key_schema = [{"AttributeName": "waitlist_id", "KeyType": "HASH"}]
    attribute_definitions = [
        {"AttributeName": "waitlist_id", "AttributeType": "S"},
        {"AttributeName": "item_id", "AttributeType": "S"},
    ]
    global_secondary_indexes = [
        {
            "IndexName": "ItemIdIndex",
            "KeySchema": [{"AttributeName": "item_id", "KeyType": "HASH"}],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
    ]
    provisioned_throughput = None

    def __init__(self, item_id=None, option_id=None, email=None, quantity=1, name=None, status=WaitlistStatus.WAITING,
                 waitlist_id=None, created_at=None, updated_at=None, notified_at=None):
        # Owning tenant: always the request's tenant, never a payload value.
        self.tenant_id = self.current_tenant_id()
        self.waitlist_id = waitlist_id or self.generate_object_id()
        self.item_id = item_id
        self.option_id = option_id or None
        self.email = (email or "").strip().lower()
        self.quantity = safe_int(quantity) or 1
        self.name = name or None
        self.status = status or WaitlistStatus.WAITING
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or self.created_at
        self.notified_at = notified_at

    def to_dict(self):
        def iso(value):
            return utils.dt_to_iso(value) if isinstance(value, datetime) else value
        return {
            "waitlist_id": self.waitlist_id, "tenant_id": self.tenant_id, "item_id": self.item_id, "option_id": self.option_id,
            "email": self.email, "quantity": self.quantity, "name": self.name, "status": self.status,
            "created_at": iso(self.created_at), "updated_at": iso(self.updated_at), "notified_at": iso(self.notified_at),
        }

    @classmethod
    def from_dict(cls, data):
        def when(value):
            if isinstance(value, str):
                try:
                    return datetime.fromisoformat(value)
                except ValueError:
                    return None
            return value
        return cls(waitlist_id=data.get("waitlist_id"), item_id=data.get("item_id"), option_id=data.get("option_id"),
                   email=data.get("email"), quantity=data.get("quantity", 1), name=data.get("name"), status=data.get("status"),
                   created_at=when(data.get("created_at")), updated_at=when(data.get("updated_at")), notified_at=when(data.get("notified_at")))
