from datetime import datetime
from src.core.base_model import BaseModel
from src.models.constants import ItemStatus, ItemBundleType
from src.core.model_helpers.model_fields import typed_list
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
        track_inventory=False,
        quantity_on_hand=None,
        low_stock_threshold=None,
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
        # Library groups offered only when this option is selected (src/models/catalog/customization_group.py).
        self.customization_group_ids = list(dict.fromkeys(customization_group_ids or []))
        # Stock (features.inventory). `quantity_on_hand` is a cache of the option's StockMovement ledger, changed only by
        # business_logic/inventory_logic.py: null while the option is not tracked.
        self.track_inventory = normalize_bool(track_inventory, False)
        self.quantity_on_hand = safe_int(quantity_on_hand) if quantity_on_hand not in (None, "") else None
        self.low_stock_threshold = safe_int(low_stock_threshold) if low_stock_threshold not in (None, "") else None

    def to_dict(self):
        return {
            "track_inventory": self.track_inventory,
            "quantity_on_hand": self.quantity_on_hand,
            "low_stock_threshold": self.low_stock_threshold,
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
            track_inventory=data.get("track_inventory", False),
            quantity_on_hand=data.get("quantity_on_hand"),
            low_stock_threshold=data.get("low_stock_threshold"),
        )


class ItemCategory(BaseModel):
    """One more category an item belongs to, with the item's own position in it (the primary one is `Item.category_id` + `Item.sort_order`)."""
    base_table_name = "ItemCategories"
    key_schema = [{"AttributeName": "category_id", "KeyType": "HASH"}]

    def __init__(self, category_id=None, sort_order=None):
        self.category_id = category_id
        self.sort_order = int(sort_order) if sort_order not in (None, "") else None

    def to_dict(self):
        return {"category_id": self.category_id, "sort_order": self.sort_order}

    @classmethod
    def from_dict(cls, data):
        return cls(category_id=data.get("category_id"), sort_order=data.get("sort_order"))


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
        is_available=True,
        sort_order=None,
        customization_group_ids=None,
        customization_groups: list = None,      # input only, never stored: groups sent inline become library groups (ItemHandler)
        extra_categories=None,
        category_ids: list = None,              # every category of the item, the first being the primary `category_id`
        excluded_customization_group_ids=None,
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
        self._extra_categories = []
        self._category_id = category_id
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
        # Orderable now? Independent of is_front_visible (shown) and of the stock ledger: staff flip it for "out today".
        self.is_available = normalize_bool(is_available, True)
        self.sort_order = sort_order
        # Library groups (CustomizationGroups table) offered whatever the option; set through the association routes.
        self.customization_group_ids = list(dict.fromkeys(customization_group_ids or []))
        # Category groups (Category.customization_group_ids) this item opts out of.
        self.excluded_customization_group_ids = list(dict.fromkeys(excluded_customization_group_ids or []))
        self.extra_categories = extra_categories
        if category_ids:
            self.category_ids = category_ids

    # ----- categories: one primary (`category_id`, `sort_order`) and any number of extras ---------------------------------

    @property
    def category_id(self):
        return self._category_id

    @category_id.setter
    def category_id(self, value):
        self._category_id = value
        self._extra_categories = [e for e in self._extra_categories if e.category_id != value]

    @property
    def extra_categories(self):
        return self._extra_categories

    @extra_categories.setter
    def extra_categories(self, value):
        self._extra_categories = [e for e in typed_list(ItemCategory, value) if e.category_id and e.category_id != self._category_id]

    @property
    def category_ids(self) -> list:
        return [c for c in [self._category_id] + [e.category_id for e in self._extra_categories] if c]

    @category_ids.setter
    def category_ids(self, value):
        """Replace the item's categories. The primary stays when still listed, else the first becomes it; a position already
        held is kept, a new category has none yet (the handler appends it to the end)."""
        ids = list(dict.fromkeys(str(v) for v in value or [] if v))
        if not ids:
            return
        held = {e.category_id: e.sort_order for e in self._extra_categories}
        if self._category_id:
            held[self._category_id] = self.sort_order
        primary = self._category_id if self._category_id in ids else ids[0]
        if primary != self._category_id:
            self._category_id = primary
            self.sort_order = held.get(primary)
        self._extra_categories = [ItemCategory(c, held.get(c)) for c in ids if c != primary]

    def in_category(self, category_id) -> bool:
        return bool(category_id) and category_id in self.category_ids

    def position_in(self, category_id):
        """The item's sort_order inside one category (None when unset or not a member)."""
        if category_id == self._category_id:
            return self.sort_order
        return next((e.sort_order for e in self._extra_categories if e.category_id == category_id), None)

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

    def option(self, option_id):
        """This item's option with that id, or None."""
        return next((o for o in self.options if o.option_id == option_id), None)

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
            "category_ids": self.category_ids,
            "categories": [{"category_id": self.category_id, "sort_order": self.sort_order}] * bool(self.category_id)
                          + [e.to_dict() for e in self._extra_categories],
            "extra_categories": [e.to_dict() for e in self._extra_categories],
            "excluded_customization_group_ids": list(self.excluded_customization_group_ids),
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
            "is_available": self.is_available,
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
            is_available=data.get("is_available", True),
            customization_group_ids=data.get("customization_group_ids") or [],
            extra_categories=data.get("extra_categories") or [],
            category_ids=data.get("category_ids") or None,
            excluded_customization_group_ids=data.get("excluded_customization_group_ids") or [],
            sort_order=(
                int(data["sort_order"])
                if data.get("sort_order") not in (None, "")
                else None
            ),
        )
