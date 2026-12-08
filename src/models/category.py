from datetime import datetime
from src.models.base_model import BaseModel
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
        category_id=None,
        name=None,
        description=None,
        status=CategoryStatus.INACTIVE,
        created_at=None,
        updated_at=None,
        sort_order=None,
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
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None
        }

    @classmethod
    def from_dict(cls, data):
        # Defensive: handle both string and datetime for created_at/updated_at
        def parse_dt(val):
            if val is None:
                return None
            if isinstance(val, datetime):
                return val
            try:
                return datetime.fromisoformat(val)
            except Exception:
                return datetime.now()

        def parse_sort_order(val):
            if val is None or val == "":
                return None
            try:
                return int(val)
            except (TypeError, ValueError):
                return None

        return cls(
            category_id=data.get("category_id"),
            name=data.get("name"),
            description=data.get("description"),
            status=data.get("status", CategoryStatus.INACTIVE),
            created_at=parse_dt(data.get("created_at")),
            updated_at=parse_dt(data.get("updated_at")),
            sort_order=parse_sort_order(data.get("sort_order")),
        )