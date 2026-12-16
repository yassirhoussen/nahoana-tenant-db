from datetime import datetime
from decimal import Decimal
from src.utils import utils
from src.core.model_helpers.model_fields import parse_datetime
from src.models.base_model import BaseModel
from src.models.constants import DiscountType, DiscountScope, DiscountStatus, DiscountApplyType

class Discount(BaseModel):
    base_table_name = "Discounts"
    key_schema=[
        {'AttributeName': 'discount_id', 'KeyType': 'HASH'}
    ]
    attribute_definitions=[
        {'AttributeName': 'discount_id', 'AttributeType': 'S'},
        {'AttributeName': 'code', 'AttributeType': 'S'},
        {'AttributeName': 'status', 'AttributeType': 'S'}
    ]
    global_secondary_indexes = [
        {
            'IndexName': 'CodeIndex',
            'KeySchema': [
                {'AttributeName': 'code', 'KeyType': 'HASH'},
                {'AttributeName': 'status', 'KeyType': 'RANGE'}
            ],
            'Projection': {
                'ProjectionType': 'ALL'
            },
            'ProvisionedThroughput': {
                'ReadCapacityUnits': 1,
                'WriteCapacityUnits': 1
            }
        },
        {
            'IndexName': 'StatusIndex',
            'KeySchema': [{'AttributeName': 'status', 'KeyType': 'HASH'}],
            'Projection': {'ProjectionType': 'ALL'},
            'ProvisionedThroughput': {
                'ReadCapacityUnits': 1,
                'WriteCapacityUnits': 1
            }
        }
    ]        
    provisioned_throughput = None

    def __init__(
        self,
        name: str,
        start_datetime: datetime,
        end_datetime: datetime,
        min_quantity: int = 0,
        discount_id: str = None,
        discount_value: Decimal = None,  # This can be either price or percent
        type: str = DiscountType.PERCENT,  # 'percent', 'price' or 'fixed'
        scope: str = DiscountScope.ITEM,  # 'order', 'item', 'associated_items' or 'category'
        item_id: str = None,               # For item-specific discount
        associated_item_ids: list = None,    # For associated items discount
        category_id: str = None,            # For category-specific discount
        description: str = None,
        code: str = None,                       # Optional discount code
        status: str = DiscountStatus.INACTIVE,
        created_at=None,
        updated_at=None,
        discountApplyType: str = DiscountApplyType.PRE_TAX  # Default to pre-tax discount
    ):
        # Owning tenant: always the request's tenant, never a payload value.
        # Set once; see BaseModel.current_tenant_id() / __setattr__.
        self.tenant_id = self.current_tenant_id()
        self.name = name
        self.discount_id = discount_id or self.generate_object_id()
        self.discount_value = Decimal(discount_value if discount_value is not None else 0)
        self.type = type
        # Always parse to datetime using utils.parse_datetime
        self.start_datetime = utils.parse_datetime(start_datetime)
        self.end_datetime = utils.parse_datetime(end_datetime)
        self.min_quantity = min_quantity
        self.scope = scope
        self.item_id = item_id
        self.associated_item_ids = associated_item_ids or []
        self.category_id = category_id
        self.description = description  # <-- fixed typo (removed comma)
        self.code = code or str(utils.generate_uuid()).upper()  # Generate a unique code if not provided
        self.status = status
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()
        self.discountApplyType = discountApplyType

    @property
    def is_active(self):
        return self.status == DiscountStatus.ACTIVE and \
               self.start_datetime <= datetime.now() <= self.end_datetime
               
    def to_dict(self):
        return {
            "name": self.name,
            "tenant_id": self.tenant_id,
            "discount_id": self.discount_id,
            "discount_value": str(self.discount_value) if self.discount_value else Decimal("0.00"),
            "type": self.type,
            "start_datetime": utils.dt_to_iso(self.start_datetime),
            "end_datetime": utils.dt_to_iso(self.end_datetime),
            "min_quantity": self.min_quantity,
            "scope": self.scope,
            "item_id": self.item_id,
            "associated_item_ids": self.associated_item_ids,
            "category_id": self.category_id,
            "description": self.description,
            "code": self.code,
            "status": self.status,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "discountApplyType": self.discountApplyType
        }
    
    @classmethod
    def from_dict(cls, data):
        return cls(
            name=data.get("name"),
            discount_id=data.get("discount_id", cls.generate_object_id()),
            start_datetime=parse_datetime(data.get("start_datetime")),
            end_datetime=parse_datetime(data.get("end_datetime")),
            min_quantity=int(data.get("min_quantity") or 0),   # DynamoDB hands numbers back as Decimal
            scope=data.get("scope", DiscountScope.ITEM),
            item_id=data.get("item_id"),
            associated_item_ids=data.get("associated_item_ids", []),
            category_id=data.get("category_id"),
            description=data.get("description"),
            code=data.get("code"),
            status=data.get("status", DiscountStatus.INACTIVE),
            created_at=parse_datetime(data.get("created_at")),
            updated_at=parse_datetime(data.get("updated_at")),
            discountApplyType=data.get("discountApplyType", DiscountApplyType.PRE_TAX),
            discount_value=data.get("discount_value", Decimal(0.00)),  # Handle both price and percent
            type=data.get("type", DiscountType.PERCENT)
        )