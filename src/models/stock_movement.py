from datetime import datetime

from src.models.base_model import BaseModel
from src.models.constants import StockMovementType
from src.utils import utils
from src.utils.utils import safe_int


class StockMovement(BaseModel):
    """
    One row of an option's stock ledger (features.inventory): append-only, never edited or deleted. `delta` is signed;
    `resulting_balance` is the option's quantity right after this row, written in the same transaction as the item's
    `quantity_on_hand`. Exactly one of `order_id` (sale / return) and `user_id` (a manual movement) is set.
    """

    base_table_name = "StockMovements"
    key_schema = [{"AttributeName": "movement_id", "KeyType": "HASH"}]
    attribute_definitions = [
        {"AttributeName": "movement_id", "AttributeType": "S"},
        {"AttributeName": "option_id", "AttributeType": "S"},
        {"AttributeName": "order_id", "AttributeType": "S"},
        {"AttributeName": "created_at", "AttributeType": "S"},
    ]
    global_secondary_indexes = [
        {
            "IndexName": "OptionIdIndex",
            "KeySchema": [{"AttributeName": "option_id", "KeyType": "HASH"}, {"AttributeName": "created_at", "KeyType": "RANGE"}],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
        {
            "IndexName": "OrderIdIndex",
            "KeySchema": [{"AttributeName": "order_id", "KeyType": "HASH"}],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
    ]
    provisioned_throughput = None

    def __init__(self, item_id=None, option_id=None, movement_type=None, delta=0, resulting_balance=0, reason=None,
                 order_id=None, user_id=None, movement_id=None, created_at=None, updated_at=None, count_id=None):
        # Owning tenant: always the request's tenant, never a payload value.
        self.tenant_id = self.current_tenant_id()
        self.movement_id = movement_id or self.generate_object_id()
        self.item_id = item_id
        self.option_id = option_id
        self.movement_type = movement_type
        self.delta = safe_int(delta)
        self.resulting_balance = safe_int(resulting_balance)
        self.reason = reason or None
        self.order_id = order_id or None
        self.user_id = user_id or None
        self.count_id = count_id or None            # the stock count whose sign-off wrote this row
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or self.created_at

    def to_dict(self):
        return {
            "movement_id": self.movement_id,
            "tenant_id": self.tenant_id,
            "item_id": self.item_id,
            "option_id": self.option_id,
            "movement_type": self.movement_type,
            "delta": self.delta,
            "resulting_balance": self.resulting_balance,
            "reason": self.reason,
            "order_id": self.order_id,
            "user_id": self.user_id,
            "count_id": self.count_id,
            "created_at": utils.dt_to_iso(self.created_at) if isinstance(self.created_at, datetime) else self.created_at,
            "updated_at": utils.dt_to_iso(self.updated_at) if isinstance(self.updated_at, datetime) else self.updated_at,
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
        return cls(
            movement_id=data.get("movement_id"), item_id=data.get("item_id"), option_id=data.get("option_id"),
            movement_type=data.get("movement_type"), delta=data.get("delta", 0), resulting_balance=data.get("resulting_balance", 0),
            reason=data.get("reason"), order_id=data.get("order_id"), user_id=data.get("user_id"), count_id=data.get("count_id"),
            created_at=when(data.get("created_at")), updated_at=when(data.get("updated_at")),
        )
