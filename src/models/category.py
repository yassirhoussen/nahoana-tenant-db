from datetime import datetime
from src.models.base_model import BaseModel
from src.core.model_helpers.model_fields import optional_int, parse_datetime
from src.models.constants import CategoryStatus


class Category(BaseModel):
    base_table_name = "Categories"
    key_schema = [
        {'AttributeName': 'category_id', 'KeyType': 'HASH'}
    ]
    attribute_definitions = [
        {'AttributeName': 'category_id', 'AttributeType': 'S'},
        {'AttributeName': 'name', 'AttributeType': 'S'},
    ]
    global_secondary_indexes = [
        {
            'IndexName': 'NameIndex',
            'KeySchema': [
                {'AttributeName': 'name', 'KeyType': 'HASH'}
            ],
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
        category_id: str = None,
        name: str = None,
        description: str = None,
        status: str = CategoryStatus.INACTIVE,
        created_at=None,
        updated_at=None,
        sort_order: int = None,
        customization_group_ids: list = None,
    ):
        # Owning tenant: always the request's tenant, never a payload value.
        # Set once; see BaseModel.current_tenant_id() / __setattr__.
        self.tenant_id = self.current_tenant_id()
        # Only generate a new ID if not provided
        self.category_id = category_id or self.generate_object_id()
        self.name = name
        self.description = description
        self.status = status
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()
        self.sort_order = sort_order
        # Library groups offered on every item of this category (an item can opt out: Item.excluded_customization_group_ids).
        self.customization_group_ids = list(dict.fromkeys(customization_group_ids or []))

    @property
    def is_active(self):
        return self.status == CategoryStatus.ACTIVE

    def to_dict(self):
        return {
            "category_id": self.category_id,
            "tenant_id": self.tenant_id,
            "name": self.name,
            "description": self.description,
            "is_active": self.is_active,
            "status": self.status,
            "sort_order": self.sort_order,
            "customization_group_ids": list(self.customization_group_ids),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            category_id=data.get("category_id"),
            name=data.get("name"),
            description=data.get("description"),
            status=data.get("status", CategoryStatus.INACTIVE),
            created_at=parse_datetime(data.get("created_at"), on_error=datetime.now()),
            updated_at=parse_datetime(data.get("updated_at"), on_error=datetime.now()),
            sort_order=optional_int(data.get("sort_order")),
            customization_group_ids=data.get("customization_group_ids") or [],
        )