from datetime import datetime
from src.models.base_model import BaseModel
from src.models.constants import ItemStatus, ItemBundleType
from src.utils.model_fields import typed_list
from src.utils.utils import safe_decimal, safe_int, normalize_bool


class ItemImage(BaseModel):
    base_table_name = "ItemImages"
    key_schema = [{"AttributeName": "image_id", "KeyType": "HASH"}]

    def __init__(
        self,
        url=None,
        image_id=None,
        image_buffer=None,
        sort_order=0,
        status=ItemStatus.INACTIVE,
    ):
        self.image_id = self.generate_object_id() if not image_id else image_id
        self.url = url
        self.image_buffer = image_buffer
        self.sort_order = safe_int(sort_order)
        self.status = status

    def to_dict(self):
        return {
            "url": self.url,
            "image_buffer": self.image_buffer or "",
            "sort_order": safe_int(self.sort_order),
            "image_id": self.image_id,
            "status": self.status,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            url=data.get("url"),
            image_id=data.get("image_id"),
            image_buffer=data.get("image_buffer"),
            sort_order=data.get("sort_order", 0),
            status=data.get("status", ItemStatus.INACTIVE),
        )


class ItemSize(BaseModel):
    base_table_name = "ItemSizes"
    key_schema = [{"AttributeName": "size_id", "KeyType": "HASH"}]

    def __init__(
        self,
        size_id=None,
        name=None,
        size=None,
        price="0.00",
        status=ItemStatus.INACTIVE,
        bundle_available=True,
        bundle_price="0.00",
    ):
        self.size_id = self.generate_object_id() if not size_id else size_id
        self.name = name
        self.size = safe_int(size)
        self.price = safe_decimal(price)
        self.status = status
        self.bundle_available = bundle_available
        self.bundle_price = safe_decimal(bundle_price)

    def to_dict(self):
        return {
            "size_id": self.size_id,
            "name": self.name,
            "size": safe_int(self.size),
            "price": safe_decimal(self.price),
            "status": self.status,
            "bundle_available": self.bundle_available,
            "bundle_price": safe_decimal(self.bundle_price),
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            size_id=data.get("size_id"),
            name=data.get("name"),
            size=data.get("size"),
            price=data.get("price", "0.00"),
            status=data.get("status", ItemStatus.INACTIVE),
            bundle_available=data.get("bundle_available", True),
            bundle_price=data.get("bundle_price", "0.00"),
        )


class ItemOption(BaseModel):
    base_table_name = "ItemOptions"
    key_schema = [{"AttributeName": "option_id", "KeyType": "HASH"}]

    def __init__(
        self,
        option_id=None,
        name=None,
        price=None,
        status=ItemStatus.INACTIVE,
        bundle_available=True,
        bundle_price=None,
        capacity=None,
        price_range = "0",
        sort_order=None,
        customization_group_ids=None,
    ):
        self.option_id = self.generate_object_id() if not option_id else option_id
        self.name = name
        self.price = safe_decimal(price)
        self.price_range = price_range
        self.status = status
        self.bundle_available = bundle_available
        self.bundle_price = safe_decimal(bundle_price)
        self.capacity = safe_int(capacity) if capacity is not None else None
        self.sort_order = int(sort_order) if sort_order not in (None, "") else None
        # Library groups offered only when this option is selected (src/models/customization_group.py).
        self.customization_group_ids = list(dict.fromkeys(customization_group_ids or []))


    def to_dict(self):
        return {
            "option_id": self.option_id,
            "customization_group_ids": list(self.customization_group_ids),
            "name": self.name,
            "price": safe_decimal(self.price),
            "price_range": self.price_range,
            "status": self.status,
            "bundle_available": self.bundle_available,
            "bundle_price": safe_decimal(self.bundle_price),
            "sort_order": self.sort_order,
            "capacity": self.capacity,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            option_id=data.get("option_id"),
            name=data.get("name"),
            price=data.get("price"),
            status=data.get("status", ItemStatus.INACTIVE),
            bundle_available=data.get("bundle_available", True),
            bundle_price=data.get("bundle_price"),
            capacity=data.get("capacity"),
            price_range=data.get("price_range", "0"),
            sort_order=data.get("sort_order"),
            customization_group_ids=data.get("customization_group_ids") or [],
        )


class Item(BaseModel):
    base_table_name = "Items"
    ITEM_ID_PREFIX = "item_"
    key_schema = [{"AttributeName": "item_id", "KeyType": "HASH"}]
    attribute_definitions = [
        {"AttributeName": "item_id", "AttributeType": "S"},
        {"AttributeName": "sku", "AttributeType": "S"},
        {"AttributeName": "category_id", "AttributeType": "S"},
    ]
    global_secondary_indexes = [
        {
            "IndexName": "SkuIndex",
            "KeySchema": [{"AttributeName": "sku", "KeyType": "HASH"}],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
        {
            "IndexName": "CategoryIndex",
            "KeySchema": [{"AttributeName": "category_id", "KeyType": "HASH"}],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
    ]
    provisioned_throughput = None

    def __init__(
        self,
        item_id=None,
        name=None,
        quantity=1,
        price="0.00",
        sku="",
        description=None,
        short_description=None,
        images=None,
        category_id=None,
        options=None,
        sizes=None,
        related_items=None,
        status=ItemStatus.INACTIVE,
        created_at=None,
        updated_at=None,
        item_type=ItemBundleType.SINGLE,
        combo_items=None,
        is_taxable=True,
        is_front_visible=True,
        sort_order=None,
        customization_group_ids=None,
        customization_groups: list = None,      # input only, never stored: groups sent inline become library groups (ItemHandler)
    ):
        # Owning tenant: always the request's tenant, never a payload value.
        # Set once; see BaseModel.current_tenant_id() / __setattr__.
        self.tenant_id = self.current_tenant_id()
        self.item_id = item_id or self.generate_object_id()
        self.name = name
        self.quantity = safe_int(quantity)
        self.price = safe_decimal(price)
        self.description = description
        self.short_description = short_description or ""
        self.images = images
        self.category_id = category_id
        self.options = options
        self.sizes = sizes
        self.sku = sku
        self.related_items = related_items or []
        self.status = status
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()
        self.item_type = item_type
        # Not typed yet: no defined shape and nothing reads it (stored as sent).
        self.combo_items = combo_items or []
        self.is_taxable = normalize_bool(is_taxable, True)
        self.is_front_visible = normalize_bool(is_front_visible, True)
        self.sort_order = sort_order
        # Library groups (CustomizationGroups table) offered whatever the option; set through the association routes.
        self.customization_group_ids = list(dict.fromkeys(customization_group_ids or []))

    @property
    def is_active(self):
        return self.status == ItemStatus.ACTIVE

    # Typed embedded lists. The update handlers assign request values with
    # setattr(), so they convert on every assignment, not only in from_dict.
    @property
    def options(self):
        return self._options

    @options.setter
    def options(self, value):
        self._options = typed_list(ItemOption, value)

    @property
    def sizes(self):
        return self._sizes

    @sizes.setter
    def sizes(self, value):
        self._sizes = typed_list(ItemSize, value)

    @property
    def images(self):
        return self._images

    @images.setter
    def images(self, value):
        self._images = typed_list(ItemImage, value)

    @staticmethod
    def serialize_list(obj_list):
        # Converts a list of objects to a list of dicts if needed
        result = []
        for obj in obj_list:
            if hasattr(obj, "to_dict"):
                result.append(obj.to_dict())
            elif isinstance(obj, dict):
                result.append(obj)
            else:
                result.append(str(obj))
        return result

    @staticmethod
    def _sorted_options(options):
        # Ascending by sort_order, name-alpha tiebreak when null/equal —
        # null sorts after any option with an explicit value (see
        # docs/CATEGORY_ITEM_SORT_ORDER_REQUEST.md Gap 4).
        options_out = Item.serialize_list(options)
        options_out.sort(
            key=lambda o: (
                o.get("sort_order") is None,
                o.get("sort_order") or 0,
                (o.get("name") or "").lower(),
            )
        )
        return options_out

    def to_dict(self):
        return {
            "item_id": self.item_id,
            "tenant_id": self.tenant_id,
            "name": self.name,
            "quantity": safe_int(self.quantity),
            "price": safe_decimal(self.price),
            "description": self.description,
            "short_description": self.short_description,
            "category_id": self.category_id,
            "sku": self.sku,
            "related_items": self.related_items,
            "options": self._sorted_options(self.options),
            "sizes": self.serialize_list(self.sizes),
            "images": self.serialize_list(self.images),
            "is_active": self.is_active,
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "item_type": self.item_type,
            "combo_items": self.serialize_list(self.combo_items),
            "is_taxable": self.is_taxable,
            "is_front_visible": self.is_front_visible,
            "customization_group_ids": list(self.customization_group_ids),
            "sort_order": self.sort_order,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            item_id=data.get("item_id"),
            name=data.get("name"),
            quantity=data.get("quantity", 1),
            price=data.get("price", "0.00"),
            sku=data.get("sku", ""),
            description=data.get("description"),
            short_description=data.get("short_description", ""),
            images=data.get("images") or [],
            category_id=data.get("category_id"),
            options=data.get("options") or [],
            sizes=data.get("sizes") or [],
            related_items=data.get("related_items", []),
            status=data.get("status", ItemStatus.INACTIVE),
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
            item_type=data.get("item_type", ItemBundleType.SINGLE),
            combo_items=data.get("combo_items") or [],
            is_taxable=data.get("is_taxable", True),
            # Records loaded from DynamoDB that pre-date this field default to False
            # (not visible on front end until explicitly set). New items created via
            # the constructor still default to True (see __init__).
            is_front_visible=data["is_front_visible"] if "is_front_visible" in data else False,
            customization_group_ids=data.get("customization_group_ids") or [],
            sort_order=(
                int(data["sort_order"])
                if data.get("sort_order") not in (None, "")
                else None
            ),
        )
