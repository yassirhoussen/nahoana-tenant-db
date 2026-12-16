"""
Customization groups (docs/new/CUSTOMIZATION_GROUP_LIBRARY_REQUEST.md).

A `CustomizationGroup` is a record of the `CustomizationGroups` table, written once and shared: items and options point at
it by id (`Item.customization_group_ids`, `ItemOption.customization_group_ids`). Its `CustomizationChoice`s are embedded in
it. Orders snapshot the group and choice names when placed, so editing a shared group never changes an existing order.
"""
from datetime import datetime

from src.models.base_model import BaseModel
from src.core.model_helpers.model_fields import parse_datetime, typed_list
from src.utils.utils import normalize_bool, safe_decimal, safe_int


class CustomizationChoice(BaseModel):
    """One selectable choice inside a group; always embedded in its group."""
    base_table_name = "custchoices"
    key_schema = [{"AttributeName": "choice_id", "KeyType": "HASH"}]

    def __init__(
        self,
        choice_id=None,
        name=None,
        price_modifier="0.00",
        status="active",
        sort_order=0,
    ):
        self.choice_id = choice_id or self.generate_object_id()
        self.name = name
        self.price_modifier = safe_decimal(price_modifier)
        self.status = status
        self.sort_order = safe_int(sort_order)

    def to_dict(self):
        return {
            "choice_id": self.choice_id,
            "name": self.name,
            "price_modifier": str(self.price_modifier),
            "status": self.status,
            "sort_order": self.sort_order,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            choice_id=data.get("choice_id"),
            name=data.get("name"),
            price_modifier=data.get("price_modifier", "0.00"),
            status=data.get("status", "active"),
            sort_order=data.get("sort_order", 0),
        )


class CustomizationGroup(BaseModel):
    base_table_name = "CustomizationGroups"
    key_schema = [{"AttributeName": "customization_group_id", "KeyType": "HASH"}]
    attribute_definitions = [{"AttributeName": "customization_group_id", "AttributeType": "S"}]
    global_secondary_indexes = []
    provisioned_throughput = None

    def __init__(
        self,
        customization_group_id: str = None,
        name: str = None,
        description: str = None,
        type: str = "slot_fill",
        is_required: bool = True,
        min_quantity_per_choice: int = 1,
        max_quantity_per_choice: int = None,
        sort_order: int = 0,
        status: str = "active",
        choices=None,
        created_at=None,
        updated_at=None,
    ):
        self.tenant_id = self.current_tenant_id()
        self.customization_group_id = customization_group_id or self.generate_object_id()
        self.name = name
        self.description = description
        self.type = type
        self.is_required = normalize_bool(is_required, True)
        self.min_quantity_per_choice = safe_int(min_quantity_per_choice) if min_quantity_per_choice is not None else 1
        self.max_quantity_per_choice = safe_int(max_quantity_per_choice) if max_quantity_per_choice is not None else None
        self.sort_order = safe_int(sort_order)
        self.status = status
        self.choices = typed_list(CustomizationChoice, choices)
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()

    @property
    def is_active(self):
        return self.status == "active"

    def to_group_dict(self) -> dict:
        """The group as an embedded group looks (the shape order logic and consumers already read)."""
        return {
            "customization_group_id": self.customization_group_id,
            "name": self.name,
            "type": self.type,
            "is_required": self.is_required,
            "min_quantity_per_choice": self.min_quantity_per_choice,
            "max_quantity_per_choice": self.max_quantity_per_choice,
            "sort_order": self.sort_order,
            "status": self.status,
            "choices": [c.to_dict() for c in self.choices],
        }

    def to_dict(self):
        return {
            **self.to_group_dict(),
            "tenant_id": self.tenant_id,
            "description": self.description,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            customization_group_id=data.get("customization_group_id"),
            name=data.get("name"),
            description=data.get("description"),
            type=data.get("type", "slot_fill"),
            is_required=data.get("is_required", True),
            min_quantity_per_choice=data.get("min_quantity_per_choice", 1),
            max_quantity_per_choice=data.get("max_quantity_per_choice"),
            sort_order=data.get("sort_order", 0),
            status=data.get("status", "active"),
            choices=data.get("choices") or [],
            created_at=parse_datetime(data.get("created_at"), on_error=datetime.now()),
            updated_at=parse_datetime(data.get("updated_at"), on_error=datetime.now()),
        )
