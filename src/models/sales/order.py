from datetime import datetime
from decimal import Decimal
from src.core.base_model import BaseModel
from src.models.address import Address

from src.models.constants import OrderStatus, DeliveryMethod
from src.core.model_helpers.model_fields import typed_list
from src.utils.utils import safe_decimal, safe_int, normalize_bool


class OrderOverride:
    def __init__(
        self,
        user_id,
        delivery_address=None,
        delivery_method=None,
        delivery_date=None,
        created_at=None,
        status=None,
        updated_at=None,
    ):
        self.delivery_method = delivery_method or DeliveryMethod.DELIVERY
        self.delivery_date = delivery_date
        self.status = status or OrderStatus.DRAFT
        if isinstance(delivery_address, dict):
            self.delivery_address = Address.from_dict(delivery_address)
        elif isinstance(delivery_address, Address):
            self.delivery_address = delivery_address
        else:
            self.delivery_address = None  # <-- Fix: allow None for override
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()
        self.user_id = user_id  # user association

    def to_dict(self):
        return {
            "user_id": self.user_id,
            "delivery_address": (
                self.delivery_address.to_dict() if self.delivery_address else None
            ),
            "delivery_method": self.delivery_method,
            "delivery_date": self.delivery_date,
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    @classmethod
    def from_dict(cls, data):
        delivery_address = data.get("delivery_address")
        if isinstance(delivery_address, dict):
            delivery_address = Address.from_dict(delivery_address)
        elif delivery_address is None:
            delivery_address = None
        return cls(
            user_id=data.get("user_id"),
            delivery_address=delivery_address,
            delivery_method=data.get("delivery_method", DeliveryMethod.DELIVERY),
            status=data.get("status", OrderStatus.DRAFT),
            delivery_date=data.get("delivery_date"),
            created_at=(
                datetime.fromisoformat(data["created_at"])
                if data.get("created_at")
                else None
            ),
            updated_at=(
                datetime.fromisoformat(data["updated_at"])
                if data.get("updated_at")
                else None
            ),
        )


class CustomizationSelection:
    """One chosen option inside a customization group, e.g. "Madagascar Vanilla" x2.
    Names are snapshotted at order time (OrderLogic.snapshot_customizations), so
    they stay as ordered even if the item master changes later."""

    def __init__(self, choice_id, choice_name="", quantity=1):
        self.choice_id = choice_id
        self.choice_name = choice_name or ""
        self.quantity = safe_int(quantity)

    def to_dict(self):
        return {
            "choice_id": self.choice_id,
            "choice_name": self.choice_name,
            "quantity": self.quantity,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            choice_id=data.get("choice_id"),
            choice_name=data.get("choice_name", ""),
            quantity=data.get("quantity", 1),
        )


class OrderItemCustomization:
    """The customer's selections for one customization group of an order line."""

    def __init__(self, customization_group_id, group_name="", selections=None):
        self.customization_group_id = customization_group_id
        self.group_name = group_name or ""
        self.selections = typed_list(CustomizationSelection, selections)

    def summary(self):
        """"Choice A ×1, Choice B ×2": the text shown under the line in emails and invoices."""
        return ", ".join(f"{sel.choice_name} ×{sel.quantity}" for sel in self.selections)

    def to_dict(self):
        return {
            "customization_group_id": self.customization_group_id,
            "group_name": self.group_name,
            "selections": [sel.to_dict() for sel in self.selections],
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            customization_group_id=data.get("customization_group_id"),
            group_name=data.get("group_name", ""),
            selections=data.get("selections") or [],
        )


class OrderItem:
    def __init__(self, item_id, quantity, option_id="", price=None, is_taxable=True, customizations=None):
        self.item_id = item_id
        self.quantity = safe_int(quantity)
        self.option_id = option_id  # Placeholder for any selected options or modifiers
        self.price = safe_decimal(price)  # Optional, can be calculated later
        self.is_taxable = normalize_bool(is_taxable, default=True)
        # List of OrderItemCustomization, or None when the line has none.
        self.customizations = typed_list(OrderItemCustomization, customizations) or None

    def to_dict(self):
        d = {
            "item_id": self.item_id,
            "quantity": self.quantity,
            "option_id": self.option_id,
            "price": str(self.price) if isinstance(self.price, Decimal) else self.price,
            "is_taxable": self.is_taxable,
        }
        if self.customizations:
            d["customizations"] = [c.to_dict() for c in self.customizations]
        return d

    @classmethod
    def from_dict(cls, data):
        return cls(
            item_id=data.get("item_id"),
            quantity=data.get("quantity"),
            option_id=data.get("option_id", ""),
            price=data.get("price"),
            is_taxable=data.get("is_taxable", True),
            customizations=data.get("customizations") or None,
        )


class Order(BaseModel):
    base_table_name = "Orders"
    key_schema = [{"AttributeName": "order_id", "KeyType": "HASH"}]
    attribute_definitions = [
        {"AttributeName": "order_id", "AttributeType": "S"},
        {"AttributeName": "client_id", "AttributeType": "S"},
        {"AttributeName": "order_number", "AttributeType": "S"},
        {"AttributeName": "status", "AttributeType": "S"},
        {"AttributeName": "delivery_date", "AttributeType": "S"},
        {"AttributeName": "created_at", "AttributeType": "S"},
    ]
    global_secondary_indexes = [
        {
            "IndexName": "ClientIdIndex",
            "KeySchema": [{"AttributeName": "client_id", "KeyType": "HASH"}],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
        {
            "IndexName": "OrderNumberIndex",
            "KeySchema": [{"AttributeName": "order_number", "KeyType": "HASH"}],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
        {
            "IndexName": "StatusIndex",
            "KeySchema": [{"AttributeName": "status", "KeyType": "HASH"}],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
        {
            # Orders due in a date range (the list's delivery_date_from / delivery_date_to filter). Physically
            # tenant_id + delivery_date (BaseModel.table_indexes), so the range query only sees one tenant.
            # An order without a delivery_date is not in the index, which matches the filter (it never matches a range).
            "IndexName": "DeliveryDateIndex",
            "KeySchema": [{"AttributeName": "delivery_date", "KeyType": "HASH"}],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
        {
            # Orders created in a date range (the list's from / to filter, the dashboard windows). Physically
            # tenant_id + created_at, so a range is one Query on one tenant. Run scripts/add_gsi.py once per environment.
            "IndexName": "CreatedAtIndex",
            "KeySchema": [{"AttributeName": "created_at", "KeyType": "HASH"}],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
    ]
    provisioned_throughput = None

    def __init__(
        self,
        client_id,
        status,
        delivery_address,  # Should be an Address object
        orderItems=None,  # Optional, can be a list of OrderItem objects
        order_id=None,
        order_number=None,  # Optional, can be generated later
        discount_ids=None,  # List of applicable discount IDs
        delivery_note=None,
        delivery_date=None,
        created_at=None,
        updated_at=None,
        delivery_method=DeliveryMethod.DELIVERY,
        ovverride=None,  # List of OrderOverride objects
        source="in-store",  # "ecommerce" | "in-store"
        allow_partial_payment=False,
        access_token_hash=None,  # SHA-256 hash of the ecom capability token; never store plaintext
        active_order_link_exp=None,  # unix seconds; exp of the most-recently-minted derived order-view link token
        prep_status=None,  # "pending" | "in_prep" | "ready": the kitchen's own progress, separate from `status`
        market_id=None,  # the market the order is picked up at (or sold at); None for an order with no market
    ):
        # Owning tenant: always the request's tenant, never a payload value.
        # Set once; see BaseModel.current_tenant_id() / __setattr__.
        self.tenant_id = self.current_tenant_id()
        self.order_id = order_id or self.generate_object_id()
        self.order_number = (
            order_number
            or self.generate_unique_number("OrderNumberIndex", "order_number")
        )  # Optional, can be generated later
        self.client_id = client_id
        # self.item_ids = item_ids  # List of item IDs
        self.orderItems = typed_list(OrderItem, orderItems)  # [OrderItem]
        self.discount_ids = discount_ids or []
        self.status = status
        self.delivery_date = delivery_date
        self.delivery_note = delivery_note
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()
        self.delivery_method = delivery_method
        self.delivery_address = (
            Address.from_dict(delivery_address) if isinstance(delivery_address, dict) else delivery_address
        )  # Address or None
        self.ovverride = typed_list(OrderOverride, ovverride)  # [OrderOverride]
        self.source = source or "in-store"  # "ecommerce" | "in-store"
        self.allow_partial_payment = normalize_bool(allow_partial_payment, default=False)
        self.access_token_hash = access_token_hash
        self.active_order_link_exp = active_order_link_exp
        self.prep_status = prep_status or "pending"
        self.market_id = market_id or None

    def to_dict(self):
        return {
            "order_id": self.order_id,
            "tenant_id": self.tenant_id,
            "order_number": self.order_number,
            "client_id": self.client_id,
            "orderItems": [item.to_dict() for item in self.orderItems],
            "discount_ids": self.discount_ids,
            "delivery_note": self.delivery_note,
            "status": self.status,
            "delivery_address": (
                self.delivery_address.to_dict() if self.delivery_address else None
            ),
            "delivery_date": self.delivery_date,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "delivery_method": self.delivery_method,
            "source": self.source,
            "allow_partial_payment": self.allow_partial_payment,
            "access_token_hash": self.access_token_hash,
            "active_order_link_exp": self.active_order_link_exp,
            "prep_status": self.prep_status,
            "market_id": self.market_id,
            "ovverride": [override.to_dict() for override in self.ovverride],
        }

    @classmethod
    def from_dict(cls, data):
        # Rebuild Address object if delivery_address is present as dict
        delivery_address = (
            Address.from_dict(data["delivery_address"])
            if isinstance(data.get("delivery_address"), dict)
            else None
        )
        return cls(
            order_id=data.get("order_id"),
            order_number=data.get("order_number"),
            client_id=data.get("client_id"),
            orderItems=data.get("orderItems") or [],
            discount_ids=data.get("discount_ids"),
            status=data.get("status"),
            delivery_address=delivery_address,
            delivery_note=data.get("delivery_note"),
            delivery_date=data.get("delivery_date"),
            created_at=(
                datetime.fromisoformat(data["created_at"])
                if data.get("created_at")
                else None
            ),
            updated_at=(
                datetime.fromisoformat(data["updated_at"])
                if data.get("updated_at")
                else None
            ),
            delivery_method=data.get("delivery_method", "Delivery"),
            source=data.get("source", "in-store"),
            allow_partial_payment=data.get("allow_partial_payment", False),
            access_token_hash=data.get("access_token_hash"),
            active_order_link_exp=data.get("active_order_link_exp"),
            prep_status=data.get("prep_status"),
            market_id=data.get("market_id"),
            ovverride=data.get("ovverride") or [],
        )
