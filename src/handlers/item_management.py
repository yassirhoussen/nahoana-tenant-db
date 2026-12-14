"""
Items on BaseHandler (docs/new/ITEM_HANDLER.md). The standard routes (list, find by id / sku / category / status, create,
update, soft delete, bulk create / update) come from BaseHandler and the Item model; what is specific to items lives in
src/business_logic/item_logic.py: the append-to-end `sort_order` defaults, the embedded options / sizes / images,
associated items, status changes and the customization groups and choices.

What changes for a caller:
  - a body field the API doesn't know, or a value of the wrong type, is a 400 VALIDATION_FAILED with per-field `errors[]`
    (every item write used to `setattr` whatever it was sent); `name` is required on create;
  - `DELETE /delete/<id>` really deletes now: it is the standard soft delete (status "deleted"); it used to save the item
    unchanged and answer success;
  - `GET /sku/<sku>` works (it asked for an index that doesn't exist); `GET /search?q=` replaces `/search?q=<query>`, a
    route whose `?` made it unreachable; `?sku`, `?name` style filters are 400s except the documented ones;
  - `GET /list/<id>/associate/available` skips an association whose item no longer exists (it crashed);
  - `PUT /update/category` moves every item or none (it moved the ones before a missing id);
  - the PUT routes also answer POST; booleans accept the strings the console posts ("true", "false").
Storefront key: `GET /list`, `GET /id/<id>`, `GET /list/category/<category_id>`, as before.
"""
from quart import g, request

from src.business_logic import item_logic
from src.dao.category_dao import CategoryDAO
from src.dao.item_dao import ItemDAO
from src.exceptions import FieldValueError, NotFound, ValidationFailed
from src.handlers.base_handler import DEFAULT_PATHS, BaseHandler, endpoint
from src.models.constants import ItemStatus
from src.models.item import Item
from src.utils.features import require_feature
from src.utils.list_query import ListQuery
from src.utils.lookup import Lookup
from src.utils.nh_blueprint import Alias
from src.utils.request_schema import parse_body
from src.utils.response import created, ok
from src.utils.schema import Enum, Field, FieldCode, Int, ListOf, Money, Obj, Raw, Schema, Str, StrList
from src.utils.utils import build_pagination, normalize_bool

STATUS = Enum(ItemStatus)


class FlexBool(Field):
    """A boolean the console may post as a form value: true / false, "true" / "false", 1 / 0, "yes" / "no", "on" / "off"."""
    TRUE, FALSE = ("true", "1", "yes", "on"), ("false", "0", "no", "off")

    def clean(self, value):
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower() if isinstance(value, (str, int)) else None
        if text in self.TRUE:
            return True
        if text in self.FALSE:
            return False
        raise FieldValueError(FieldCode.INVALID_TYPE, "must be true or false")


class MoveItems(Schema):
    item_ids = StrList(required=True, max_items=500)
    category_id = Str(required=True, allow_blank=False, max_length=64)


class Associated(Schema):
    associated_item_ids = StrList(required=True)
    action = Enum(("add", "remove"))


class Components(Schema):
    """Body of the create / update routes of options, sizes and images; the entries are validated per component."""
    item_id = Str(max_length=64)                              # create-* carry the item in the body; update-* in the URL
    options = ListOf(Raw())
    sizes = ListOf(Raw())
    images = ListOf(Raw())


class Choice(Schema):
    name = Str(required=True, allow_blank=False, max_length=200)
    price_modifier = Money(nullable=True)
    sort_order = Int(min=0, coerce=True)
    status = Enum(("active", "inactive"))


class ChoicePatch(Schema):
    partial = True
    choice_id = Str(max_length=64)
    name = Str(allow_blank=False, max_length=200)
    price_modifier = Money(nullable=True)
    sort_order = Int(min=0, coerce=True)
    status = Enum(("active", "inactive"))


class Group(Schema):
    name = Str(required=True, allow_blank=False, max_length=200)
    type = Enum(("slot_fill", "multi_select"))
    is_required = FlexBool()
    min_quantity_per_choice = Int(min=1, coerce=True)
    max_quantity_per_choice = Int(min=1, coerce=True, nullable=True)
    sort_order = Int(min=0, coerce=True)
    choices = ListOf(Obj(name=Str(required=True, allow_blank=False, max_length=200), price_modifier=Money(nullable=True),
                         sort_order=Int(min=0, coerce=True)))


class GroupPatch(Schema):
    partial = True
    customization_group_id = Str(max_length=64)               # echoed by the console, ignored
    choices = Raw()                                           # ignored: choices have their own routes
    name = Str(allow_blank=False, max_length=200)
    type = Enum(("slot_fill", "multi_select"))
    is_required = FlexBool()
    min_quantity_per_choice = Int(min=1, coerce=True)
    max_quantity_per_choice = Int(min=1, coerce=True, nullable=True)
    sort_order = Int(min=0, coerce=True)
    status = Enum(("active", "inactive"))


async def entries_of(schema, partial=None, allow_empty=False):
    """The body as a list of parsed entries: one object or an array, each validated by `schema` (a 400 names the entry)."""
    try:
        body = await request.get_json()
    except Exception:  # noqa: BLE001
        body = None
    if body is None or body == [] or body == {}:
        raise ValidationFailed("No data provided")
    entries, errors = [], []
    for index, entry in enumerate(body if isinstance(body, list) else [body]):
        parsed = schema.parse(entry, partial=partial) if isinstance(entry, dict) else None
        if parsed is None or not parsed.ok:
            errors.append({"entry": index, "errors": [e.to_dict() for e in parsed.errors] if parsed else "must be an object"})
        else:
            entries.append(parsed.data)
    if errors:
        raise ValidationFailed("The request does not fit this resource", data={"errors": errors})
    return entries


class ItemHandler(BaseHandler):
    blueprint_name = "item_management"
    model = Item
    dao = ItemDAO
    field_rules = {
        "name": Str(required=True, allow_blank=False, max_length=200),
        "quantity": Int(min=0, coerce=True),
        "price": Money(min=0),
        "sku": Str(max_length=80),
        "description": Str(max_length=5000, nullable=True),
        "short_description": Str(max_length=1000, nullable=True),
        "category_id": Str(max_length=64, nullable=True),
        "status": STATUS,
        "item_type": Enum(("single", "combo", "trio")),
        "is_taxable": FlexBool(),
        "is_front_visible": FlexBool(),
        # ignored (dropped) when the tenant has the sort_order feature off
        "sort_order": Int(min=0, coerce=True, feature="sort_order", when_disabled="ignore", nullable=True),
        "images": ListOf(Raw()), "options": ListOf(Raw()), "sizes": ListOf(Raw()),
        "related_items": StrList(), "combo_items": ListOf(Raw()), "customization_groups": ListOf(Raw()),
    }
    bulk_update_rules = {"sort_order": Int(min=0, coerce=True, feature="sort_order", when_disabled="refuse", nullable=True)}
    searchable = ("name", "sku")
    filters = ("status", "category_id")
    sortable = ("sort_order", "name", "price", "status", "created_at")
    default_sort = ("sort_order", "name")
    list_params = ("front_visible",)
    exposes = ("list", "get", "create", "update", "delete", "bulk_create", "bulk_update")
    paths = {**DEFAULT_PATHS, "bulk_update": (("PUT", "POST"), "/bulk-update")}
    lookups = {
        "sku": Lookup(index="SkuIndex", unique=True),
        "category_id": Lookup(index="CategoryIndex"),
        "status": Lookup(values=STATUS.allowed),
    }
    deleted_status = ItemStatus.DELETED
    ecom_verbs = ("list", "get")
    label = "Item"
    resource = "items"

    # ----- hooks --------------------------------------------------------------------------------------

    def build(self, data):
        item = super().build(data)
        if item.sort_order is None:
            item.sort_order = item_logic.next_sort_order(item.category_id, g.get("bulk_scope"))
        item_logic.append_option_sort_order(item.options)
        return item

    def apply(self, item, data):
        super().apply(item, data)
        if "options" in data:
            item_logic.append_option_sort_order(item.options)

    def _find_aliases(self):
        aliases = [a for a in super()._find_aliases()]
        # `/list/category/<id>` is the storefront's way to read a category's items (the plain lookup is staff-only)
        aliases.append(Alias("/list/category/<value>", {"field": "category_id"}, ecom=True, operation="items.list_by_category"))
        return aliases

    async def _page(self, records, query):
        """?front_visible=true|false keeps only the items shown (or hidden) on the storefront."""
        raw = request.args.get("front_visible")
        if raw is not None:
            wanted = normalize_bool(raw, True)
            records = [i for i in records if i.is_front_visible == wanted]
        return await super()._page(records, query)

    async def find_records(self, field, value, query, exact):
        if field == "category_id":
            found = self.find_by(field, value, exact)
            if not found:                                   # the console also passes a category NAME here
                category = CategoryDAO.find_by_attribute("name", value)
                if not category:
                    raise NotFound("Category not found")
                found = self.find_by(field, category[0].category_id, exact)
            return await self._page(found, query)
        return await super().find_records(field, value, query, exact)

    def _query(self):
        query = ListQuery.parse(request.args, searchable=self.searchable, filters=self.filters, sortable=self.sortable,
                                default_sort=self.default_sort, extra=self.list_params)
        if query.errors:
            raise ValidationFailed("The request does not fit this resource", data={"errors": [e.to_dict() for e in query.errors]})
        return query

    def _item(self, item_id):
        return item_logic.load_item(item_id)

    # ----- reads that are not the standard find -----------------------------------------------------------------

    @endpoint("/list/available", methods=["GET"], operation="items.list_available")
    async def list_available(self):
        return await self._page([i for i in self.records() if i.status == ItemStatus.ACTIVE], self._query())

    @endpoint("/list/<item_id>/associate/available", methods=["GET"], operation="items.associated_available")
    async def associated_available(self, item_id):
        found = item_logic.available_associated(self._item(item_id))
        return await ok([i.to_dict() for i in found], "Available associated items retrieved successfully" if found else "No associated items found")

    @endpoint("/search", methods=["GET"], operation="items.search")
    async def search(self):
        """Items whose name, SKU or description contains `?q=`."""
        text = (request.args.get("q") or "").strip().lower()
        if not text:
            raise ValidationFailed("Search query is required")
        hits = [i for i in self.records() if any(text in (getattr(i, f) or "").lower() for f in ("name", "sku", "description", "short_description"))]
        query = self._query()
        query.q = ""
        return await self._page(hits, query)

    # ----- one item's fields ------------------------------------------------------------------------------------------

    @endpoint("/update/category", methods=["PUT", "POST"], operation="items.move_category")
    async def move_category(self):
        data = await parse_body(MoveItems)
        items = item_logic.move_to_category(data["item_ids"], data["category_id"])
        return await ok({"item": [i.to_dict() for i in items], "category_id": data["category_id"]}, "Items updated successfully")

    @endpoint("/update/<item_id>/<status>", methods=["PUT", "POST"], operation="items.set_status")
    async def set_status(self, item_id, status):
        canonical = next((v for v in STATUS.allowed if v == status.lower()), None)
        if canonical is None:
            raise ValidationFailed("Invalid status")
        return await ok(item_logic.set_status(self._item(item_id), canonical).to_dict(), "Item status updated successfully")

    @endpoint("/update-associated-item/<item_id>", methods=["PUT", "POST"], operation="items.update_associated")
    async def update_associated(self, item_id):
        data = await parse_body(Associated)
        item = item_logic.update_associated(self._item(item_id), data["associated_item_ids"], data.get("action", "add"))
        return await ok(item.to_dict(), "Associated items updated successfully")

    # ----- options, sizes, images ---------------------------------------------------------------------------------------

    async def _components_create(self, kind):
        data = await parse_body(Components)
        if not data.get("item_id"):
            raise ValidationFailed("Item ID is required")
        item = item_logic.add_components(self._item(data["item_id"]), kind, data.get(kind) or [])
        return await created(item.to_dict(), f"{item_logic.COMPONENTS[kind][0].__name__} created successfully")

    async def _components_update(self, kind, item_id):
        data = await parse_body(Components)
        if kind not in data:
            raise ValidationFailed(f"No {kind} provided")
        item = item_logic.upsert_components(self._item(item_id), kind, data[kind])
        return await ok(item.to_dict(), f"{item_logic.COMPONENTS[kind][0].__name__} updated successfully")

    async def _component_deactivate(self, kind, item_id, component_id):
        item = item_logic.deactivate_component(self._item(item_id), kind, component_id)
        return await ok(item.to_dict(), f"{item_logic.COMPONENTS[kind][0].__name__} deactivated successfully")

    @endpoint("/create-item-option", methods=["POST"], operation="items.create_option")
    async def create_option(self):
        return await self._components_create("options")

    @endpoint("/create-item-size", methods=["POST"], operation="items.create_size")
    async def create_size(self):
        return await self._components_create("sizes")

    @endpoint("/create-item-image", methods=["POST"], operation="items.create_image")
    async def create_image(self):
        return await self._components_create("images")

    @endpoint("/update-item-option/<item_id>", methods=["PUT", "POST"], operation="items.update_option")
    async def update_option(self, item_id):
        return await self._components_update("options", item_id)

    @endpoint("/update-item-size/<item_id>", methods=["PUT", "POST"], operation="items.update_size")
    async def update_size(self, item_id):
        return await self._components_update("sizes", item_id)

    @endpoint("/update-item-image/<item_id>", methods=["PUT", "POST"], operation="items.update_image")
    async def update_image(self, item_id):
        return await self._components_update("images", item_id)

    @endpoint("/deactivate/<item_id>/option/<option_id>", methods=["PUT", "POST"], operation="items.deactivate_option")
    async def deactivate_option(self, item_id, option_id):
        return await self._component_deactivate("options", item_id, option_id)

    @endpoint("/deactivate/<item_id>/size/<size_id>", methods=["PUT", "POST"], operation="items.deactivate_size")
    async def deactivate_size(self, item_id, size_id):
        return await self._component_deactivate("sizes", item_id, size_id)

    @endpoint("/deactivate/<item_id>/image/<image_id>", methods=["PUT", "POST"], operation="items.deactivate_image")
    async def deactivate_image(self, item_id, image_id):
        return await self._component_deactivate("images", item_id, image_id)

    # ----- customization groups and choices (feature: customization) -------------------------------------------------------

    @endpoint("/<item_id>/customization-groups", methods=["GET"], operation="items.list_groups")
    async def list_groups(self, item_id):
        return await ok(item_logic.groups_sorted(self._item(item_id)), "Customization groups retrieved")

    @endpoint("/<item_id>/customization-groups", methods=["POST"], operation="items.create_group")
    @require_feature("customization")
    async def create_group(self, item_id):
        data = await parse_body(Group)
        group = item_logic.create_group(self._item(item_id), data)
        return await created(group.to_dict(), "Customization group created successfully")

    @endpoint("/<item_id>/customization-groups/<group_id>", methods=["PUT", "POST"], operation="items.update_group")
    @require_feature("customization")
    async def update_group(self, item_id, group_id):
        data = await parse_body(GroupPatch)
        group = item_logic.update_group(self._item(item_id), group_id, data)
        return await ok(group.to_dict(), "Customization group updated")

    @endpoint("/<item_id>/customization-groups/<group_id>", methods=["DELETE"], operation="items.deactivate_group")
    @require_feature("customization")
    async def deactivate_group(self, item_id, group_id):
        item_logic.deactivate_group(self._item(item_id), group_id)
        return await ok({"customization_group_id": group_id}, "Customization group deactivated")

    @endpoint("/<item_id>/customization-groups/<group_id>/choices", methods=["POST"], operation="items.create_choices")
    @require_feature("customization")
    async def create_choices(self, item_id, group_id):
        entries = await entries_of(Choice)
        added = item_logic.add_choices(self._item(item_id), group_id, entries)
        return await created(added if len(added) > 1 else added[0], "Choice(s) created successfully")

    @endpoint("/<item_id>/customization-groups/<group_id>/choices/bulk-update", methods=["PUT", "POST"], operation="items.bulk_update_choices")
    @require_feature("customization")
    async def bulk_update_choices(self, item_id, group_id):
        """One write for any number of choices; an entry that fails is reported in `errors[]`, the rest still go through."""
        try:
            body = await request.get_json()
        except Exception:  # noqa: BLE001
            body = None
        if not body:
            raise ValidationFailed("No data provided")
        entries, problems = [], []
        for entry in body if isinstance(body, list) else [body]:
            parsed = ChoicePatch.parse(entry) if isinstance(entry, dict) else None
            if parsed is None or not parsed.ok:
                problems.append({"entry": entry, "error": "; ".join(f"{e.field}: {e.message}" for e in parsed.errors) if parsed else "must be an object"})
            else:
                entries.append(parsed.data)
        result = item_logic.bulk_update_choices(self._item(item_id), group_id, entries, problems)
        return await ok(result, "Bulk update complete")

    @endpoint("/<item_id>/customization-groups/<group_id>/choices/<choice_id>", methods=["PUT", "POST"], operation="items.update_choice")
    @require_feature("customization")
    async def update_choice(self, item_id, group_id, choice_id):
        data = await parse_body(ChoicePatch)
        return await ok(item_logic.update_choice(self._item(item_id), group_id, choice_id, data).to_dict(), "Choice updated")

    @endpoint("/<item_id>/customization-groups/<group_id>/choices/<choice_id>", methods=["DELETE"], operation="items.deactivate_choice")
    @require_feature("customization")
    async def deactivate_choice(self, item_id, group_id, choice_id):
        item_logic.deactivate_choice(self._item(item_id), group_id, choice_id)
        return await ok({"choice_id": choice_id}, "Choice deactivated")


item_management = ItemHandler()
