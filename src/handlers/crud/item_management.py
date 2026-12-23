"""
Items on BaseHandler (docs/new/ITEM_HANDLER.md). The standard routes (list, find by id / sku / category / status, create,
update, soft delete, bulk create / update) come from BaseHandler and the Item model; what is specific to items lives in
src/business_logic/catalog/item_logic.py: the append-to-end `sort_order` defaults, the embedded options / sizes / images,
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
import copy as _copy

from quart import g, request

from src.business_logic.catalog import item_logic
from src.dao.catalog.category_dao import CategoryDAO
from src.dao.catalog.item_dao import ItemDAO
from src.exceptions import FieldValueError, NotFound, ValidationFailed
from src.core.base_handler import DEFAULT_PATHS, BaseHandler, endpoint
from src.models.constants import ItemStatus, StockMovementType, UserRole
from src.models.catalog.item import Item
from src.core.security.caller import Caller
from src.core.api.list_query import ListQuery
from src.core.api.lookup import Lookup
from src.core.api.nh_blueprint import Alias
from src.core.api.request_schema import parse_body
from src.core.api.response import created, ok
from src.core.api.schema import Bool, Enum, Field, FieldCode, Int, ListOf, Money, Obj, Raw, Schema, Str, StrList
from src.utils.utils import build_pagination, normalize_bool
from src.business_logic.catalog.customization_library import CustomizationLibrary
from src.business_logic.catalog.item_logic import ItemLogic
from src.business_logic.customer.waitlist_logic import WaitlistLogic
from src.business_logic.inventory.inventory_logic import InventoryLogic
from src.business_logic.tenant.features import Features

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


class StockMovementBody(Schema):
    movement_type = Enum(StockMovementType.MANUAL, required=True)   # sale / return are written by orders only
    delta = Int(required=True, coerce=True)                          # signed: negative for lost / damaged / expired, positive for restock
    reason = Str(max_length=500, nullable=True)                      # required for lost / damaged / expired / adjustment


class WaitlistJoinBody(Schema):
    email = Str(required=True, allow_blank=False, max_length=254)
    quantity = Int(min=1, max=999, coerce=True)                      # how many they would like (default 1)
    option_id = Str(allow_blank=False, max_length=64, nullable=True)  # one option of the item, or the item as a whole
    name = Str(max_length=120, nullable=True)                         # first name for the email greeting


class RestockNotifyBody(Schema):
    option_id = Str(allow_blank=False, max_length=64, nullable=True)  # only this option's waiters
    dry_run = Bool()                                                  # count who would be emailed, send nothing


class MoveItems(Schema):
    item_ids = StrList(required=True, max_items=500)
    category_id = Str(allow_blank=False, max_length=64)           # legacy: move to this one category
    category_ids = StrList(max_items=50)                          # with `action`
    action = Enum(("add", "remove", "set"))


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


class GroupLinks(Schema):
    """Body of the routes that point an item (or one option) at library groups."""
    group_ids = StrList(required=True)
    action = Enum(("add", "remove", "set"))


class GroupPatch(Schema):
    partial = True
    customization_group_id = Str(max_length=64)               # echoed by the console, ignored
    choices = Raw()                                           # ignored: choices have their own routes
    library = Raw()                                           # echoed from a read, ignored
    option_ids = Raw()                                        # echoed from a read, ignored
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
        "category_ids": StrList(max_items=50),       # every category of the item; the first (or the current primary) stays `category_id`
        "status": STATUS,
        "item_type": Enum(("single", "combo", "trio")),
        "is_taxable": FlexBool(),
        "is_front_visible": FlexBool(),
        "is_available": FlexBool(),          # orderable now (independent of the stock ledger and of is_front_visible)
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
    list_params = ("front_visible", "available")
    exposes = ("list", "get", "create", "update", "delete", "bulk_create", "bulk_update")
    paths = {**DEFAULT_PATHS, "bulk_update": (("PUT", "POST"), "/bulk-update")}
    lookups = {
        "sku": Lookup(index="SkuIndex", unique=True),
        "category_id": Lookup(index="CategoryIndex"),
        "status": Lookup(values=STATUS.allowed),
    }
    readonly = ("customization_group_ids", "extra_categories", "excluded_customization_group_ids")        # only the association routes change which library groups an item uses
    deleted_status = ItemStatus.DELETED
    ecom_verbs = ("list", "get")
    label = "Item"
    resource = "items"

    # ----- hooks --------------------------------------------------------------------------------------

    def build(self, data):
        inline = (data or {}).pop("customization_groups", None)
        ItemLogic.check_categories([(data or {}).get("category_id")] + list((data or {}).get("category_ids") or []))
        seeds = InventoryLogic.prepare_options([], (data or {}).get("options"))
        item = super().build(data)
        InventoryLogic.finish_options(item, [])
        self._seed_later(item.item_id, seeds)
        ItemLogic.ensure_multi_category([], item.category_ids)
        if inline:
            item.customization_group_ids = CustomizationLibrary.create_inline(inline)
        if item.sort_order is None:
            item.sort_order = ItemLogic.next_sort_order(item.category_id, g.get("bulk_scope"))
        ItemLogic.fill_positions(item, g.get("bulk_scope"))
        ItemLogic.append_option_sort_order(item.options)
        return item

    def apply(self, item, data):
        kept = {o.option_id: list(o.customization_group_ids) for o in item.options}
        inline = data.pop("customization_groups", None)     # older consoles post groups inline: each becomes a library group
        # the legacy `category_id` is checked only when it changes: an item that already points nowhere can still be edited
        ItemLogic.check_categories([c for c in [data.get("category_id")] if c and c != item.category_id] + list(data.get("category_ids") or []))
        categories_before = list(item.category_ids)
        options_before = list(item.options)
        seeds = InventoryLogic.prepare_options(options_before, data.get("options")) if "options" in data else {}
        super().apply(item, data)
        if "options" in data:
            InventoryLogic.finish_options(item, options_before)
            self._seed_later(item.item_id, seeds)
        ItemLogic.ensure_multi_category(categories_before, item.category_ids)
        ItemLogic.fill_positions(item, g.get("bulk_scope"))
        if inline:
            item.customization_group_ids = list(item.customization_group_ids) + CustomizationLibrary.create_inline(inline)
        if "options" in data:
            # A whole-options resubmission (the console's edit form) does not carry the library links: keep them.
            for option in item.options:
                option.customization_group_ids = kept.get(option.option_id, option.customization_group_ids)
            ItemLogic.append_option_sort_order(item.options)

    @staticmethod
    def _seed_later(item_id, seeds):
        """Opening-count movements wait until the item is saved (save_audited below writes them)."""
        if seeds:
            if g.get("stock_seeds") is None:
                g.stock_seeds = {}
            g.stock_seeds[item_id] = seeds

    def save_audited(self, record, verb, before=None, expected_stored=None):
        saved = super().save_audited(record, verb, before, expected_stored)
        seeds = (g.get("stock_seeds") or {}).pop(record.item_id, None)
        if saved is not None and seeds:
            InventoryLogic.flush_seeds(record.item_id, seeds, Caller.current().actor_id)
            fresh = self.dao.get({"item_id": record.item_id}, consistent=True)      # the answer shows the opening counts just written
            if fresh is not None:
                counts = {o.option_id: o.quantity_on_hand for o in fresh.options}
                for option in record.options:
                    option.quantity_on_hand = counts.get(option.option_id, option.quantity_on_hand)
                record.updated_at = fresh.updated_at
        return saved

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
        raw = request.args.get("available")
        if raw is not None:
            wanted = normalize_bool(raw, True)
            records = [i for i in records if i.is_available == wanted]
        return await super()._page(records, query)

    def find_by(self, field, value, exact=False):
        if field == "category_id" and not exact:
            return [i for i in self.records() if i.in_category(value)]      # primary or extra category
        return super().find_by(field, value, exact)

    async def find_records(self, field, value, query, exact):
        if field == "category_id":
            category_id = value
            found = self.find_by(field, value, exact)
            if not found and CategoryDAO.get({"category_id": value}) is None:   # the console also passes a category NAME here
                category = CategoryDAO.lookup_by_index("NameIndex", "name", value)
                if not category:
                    raise NotFound("Category not found")
                category_id = category[0].category_id
                found = self.find_by(field, category_id, exact)
            # In a category's list each item shows its position in that category.
            shown = []
            for item in found:
                copy = _copy.copy(item)
                copy.sort_order = item.position_in(category_id) if item.in_category(category_id) else item.sort_order
                shown.append(copy)
            return await self._page(shown, query)
        return await super().find_records(field, value, query, exact)

    def _query(self):
        query = ListQuery.parse(request.args, searchable=self.searchable, filters=self.filters, sortable=self.sortable,
                                default_sort=self.default_sort, extra=self.list_params)
        if query.errors:
            raise ValidationFailed("The request does not fit this resource", data={"errors": [e.to_dict() for e in query.errors]})
        return query

    def _item(self, item_id):
        return ItemLogic.load_item(item_id)

    # ----- reads that are not the standard find -----------------------------------------------------------------

    @endpoint("/list/available", methods=["GET"], operation="items.list_available")
    async def list_available(self):
        return await self._page([i for i in self.records() if i.status == ItemStatus.ACTIVE], self._query())

    # ----- stock (feature: inventory) -----------------------------------------------------------------------------------

    @endpoint("/low-stock", methods=["GET"], operation="items.low_stock")
    async def low_stock(self):
        """Every tracked option with a threshold whose count is at or below it (the dashboard card and the items-list badge)."""
        Features.ensure_inventory()
        return await ok(InventoryLogic.low_stock(), "Low-stock options retrieved")

    @endpoint("/<item_id>/options/<option_id>/stock-movements", methods=["POST"], operation="items.create_stock_movement")
    async def create_stock_movement(self, item_id, option_id):
        """Record a manual movement (restock, lost, damaged, expired, adjustment); returns the row, the new count and whether it crossed the low-stock level."""
        Features.ensure_inventory()
        data = await parse_body(StockMovementBody)
        movement, on_hand, triggered = InventoryLogic.record(item_id, option_id, data["movement_type"], data["delta"],
                                                              reason=data.get("reason"), user_id=Caller.current().actor_id,
                                                              refuse_negative=True)
        return await created({"movement": movement.to_dict(), "quantity_on_hand": on_hand, "low_stock_alert_triggered": triggered},
                              "Stock movement recorded")

    # ----- waitlist for sold-out items (feature: waitlist) -----------------------------------------------------------

    @endpoint("/<item_id>/waitlist", methods=["POST"], ecom=True, role=UserRole.MANAGER, operation="items.join_waitlist")
    @Features.require_feature("waitlist")
    async def join_waitlist(self, item_id):
        """A customer (storefront key) or staff for them joins a sold-out item's waitlist; joining twice updates the quantity (200, else 201)."""
        data = await parse_body(WaitlistJoinBody)
        entry, is_new = WaitlistLogic.join(item_id, data["email"], data.get("quantity") or 1, data.get("option_id"), data.get("name"))
        # The storefront gets no one else's data: only that the request was taken.
        shown = {"waitlist_id": entry.waitlist_id, "item_id": entry.item_id, "option_id": entry.option_id,
                 "quantity": entry.quantity, "status": entry.status}
        return await (created if is_new else ok)(shown, "Added to the waitlist" if is_new else "Waitlist request updated")

    @endpoint("/<item_id>/waitlist", methods=["GET"], role=UserRole.VIEWER, operation="items.list_waitlist")
    @Features.require_feature("waitlist")
    async def list_waitlist(self, item_id):
        """Who is waiting for the item (staff). `?status=waiting|notified`."""
        status = (request.args.get("status") or "").strip() or None
        if status and status not in ("waiting", "notified"):
            raise ValidationFailed("status must be waiting or notified")
        rows = WaitlistLogic.entries(item_id, status)
        return await ok({"item_id": item_id, "count": len(rows), "entries": [r.to_dict() for r in rows]}, "Waitlist retrieved")

    @endpoint("/<item_id>/restock-notify", methods=["POST"], role=UserRole.MANAGER, operation="items.restock_notify")
    @Features.require_feature("waitlist")
    async def restock_notify(self, item_id):
        """Email the waiting customers whose item or option is in stock now (once each). `dry_run` only counts them."""
        data = await parse_body(RestockNotifyBody)
        result = WaitlistLogic.notify_restocked(item_id, data.get("option_id"), bool(data.get("dry_run")))
        return await ok(result, "Restock notifications processed")

    @endpoint("/<item_id>/options/<option_id>/stock-movements", methods=["GET"], operation="items.list_stock_movements")
    async def list_stock_movements(self, item_id, option_id):
        """One option's history, newest first (the item view's Stock History table)."""
        from src.dao.inventory.stock_movement_dao import StockMovementDAO
        Features.ensure_inventory()
        item = self._item(item_id)
        if not any(o.option_id == option_id for o in item.options):
            raise NotFound("Option not found")
        query = ListQuery.parse(request.args, sortable=("created_at", "delta"), default_sort=())
        if query.errors:
            raise ValidationFailed("The request does not fit this resource", data={"errors": [e.to_dict() for e in query.errors]})
        page, next_cursor = query.apply(list(reversed(StockMovementDAO.by_option(option_id))))
        return await ok([m.to_dict() for m in page], "Stock movements retrieved",
                        pagination=build_pagination(query.limit, query.cursor, next_cursor))

    @endpoint("/list/<item_id>/associate/available", methods=["GET"], operation="items.associated_available")
    async def associated_available(self, item_id):
        found = ItemLogic.available_associated(self._item(item_id))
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
        items = ItemLogic.move_to_category(data["item_ids"], data.get("category_id"), data.get("category_ids"), data.get("action"))
        return await ok({"item": [i.to_dict() for i in items], "category_id": data.get("category_id"),
                         "category_ids": data.get("category_ids")}, "Items updated successfully")

    @endpoint("/update/<item_id>/<status>", methods=["PUT", "POST"], operation="items.set_status")
    async def set_status(self, item_id, status):
        canonical = next((v for v in STATUS.allowed if v == status.lower()), None)
        if canonical is None:
            raise ValidationFailed("Invalid status")
        return await ok(ItemLogic.set_status(self._item(item_id), canonical).to_dict(), "Item status updated successfully")

    @endpoint("/update-associated-item/<item_id>", methods=["PUT", "POST"], operation="items.update_associated")
    async def update_associated(self, item_id):
        data = await parse_body(Associated)
        item = ItemLogic.update_associated(self._item(item_id), data["associated_item_ids"], data.get("action", "add"))
        return await ok(item.to_dict(), "Associated items updated successfully")

    # ----- options, sizes, images ---------------------------------------------------------------------------------------

    async def _components_create(self, kind):
        data = await parse_body(Components)
        if not data.get("item_id"):
            raise ValidationFailed("Item ID is required")
        item = ItemLogic.add_components(self._item(data["item_id"]), kind, data.get(kind) or [])
        return await created(item.to_dict(), f"{item_logic.COMPONENTS[kind][0].__name__} created successfully")

    async def _components_update(self, kind, item_id):
        data = await parse_body(Components)
        if kind not in data:
            raise ValidationFailed(f"No {kind} provided")
        item = ItemLogic.upsert_components(self._item(item_id), kind, data[kind])
        return await ok(item.to_dict(), f"{item_logic.COMPONENTS[kind][0].__name__} updated successfully")

    async def _component_deactivate(self, kind, item_id, component_id):
        item = ItemLogic.deactivate_component(self._item(item_id), kind, component_id)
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
        return await ok(ItemLogic.groups_sorted(self._item(item_id)), "Customization groups retrieved")

    @endpoint("/<item_id>/customization-groups", methods=["POST"], operation="items.create_group")
    @Features.require_feature("customization")
    async def create_group(self, item_id):
        data = await parse_body(Group)
        group = ItemLogic.create_group(self._item(item_id), data)
        return await created(group.to_group_dict(), "Customization group created successfully")

    @endpoint("/<item_id>/customization-groups", methods=["PUT"], operation="items.link_groups")
    @Features.require_feature("customization")
    async def link_groups(self, item_id):
        """Point the item at library groups (`action`: add, remove or set; default add): offered whatever the option."""
        data = await parse_body(GroupLinks)
        item = CustomizationLibrary.associate(self._item(item_id), data["group_ids"], data.get("action", "add"))
        return await ok(self.dump_one(item), "Customization groups updated")

    @endpoint("/<item_id>/excluded-customization-groups", methods=["PUT"], operation="items.exclude_groups")
    @Features.require_feature("customization")
    async def exclude_groups(self, item_id):
        """Opt this item out of groups its categories offer (`action`: add, remove or set; default add)."""
        data = await parse_body(GroupLinks)
        item = CustomizationLibrary.exclude_for_item(self._item(item_id), data["group_ids"], data.get("action", "add"))
        return await ok(self.dump_one(item), "Excluded customization groups updated")

    @endpoint("/<item_id>/options/<option_id>/customization-groups", methods=["PUT"], operation="items.link_option_groups")
    @Features.require_feature("customization")
    async def link_option_groups(self, item_id, option_id):
        """Point one option at library groups: offered only when that option is selected."""
        data = await parse_body(GroupLinks)
        item = CustomizationLibrary.associate(self._item(item_id), data["group_ids"], data.get("action", "add"), option_id=option_id)
        return await ok(self.dump_one(item), "Customization groups updated")

    @endpoint("/<item_id>/customization-groups/<group_id>", methods=["PUT", "POST"], operation="items.update_group")
    @Features.require_feature("customization")
    async def update_group(self, item_id, group_id):
        data = await parse_body(GroupPatch)
        group = ItemLogic.update_group(self._item(item_id), group_id, data)
        return await ok(group.to_group_dict() if hasattr(group, "to_group_dict") else group.to_dict(), "Customization group updated")

    @endpoint("/<item_id>/customization-groups/<group_id>", methods=["DELETE"], operation="items.deactivate_group")
    @Features.require_feature("customization")
    async def deactivate_group(self, item_id, group_id):
        ItemLogic.deactivate_group(self._item(item_id), group_id)
        return await ok({"customization_group_id": group_id}, "Customization group deactivated")

    @endpoint("/<item_id>/customization-groups/<group_id>/choices", methods=["POST"], operation="items.create_choices")
    @Features.require_feature("customization")
    async def create_choices(self, item_id, group_id):
        entries = await entries_of(Choice)
        added = ItemLogic.add_choices(self._item(item_id), group_id, entries)
        return await created(added if len(added) > 1 else added[0], "Choice(s) created successfully")

    @endpoint("/<item_id>/customization-groups/<group_id>/choices/bulk-update", methods=["PUT", "POST"], operation="items.bulk_update_choices")
    @Features.require_feature("customization")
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
        result = ItemLogic.bulk_update_choices(self._item(item_id), group_id, entries, problems)
        return await ok(result, "Bulk update complete")

    @endpoint("/<item_id>/customization-groups/<group_id>/choices/<choice_id>", methods=["PUT", "POST"], operation="items.update_choice")
    @Features.require_feature("customization")
    async def update_choice(self, item_id, group_id, choice_id):
        data = await parse_body(ChoicePatch)
        return await ok(ItemLogic.update_choice(self._item(item_id), group_id, choice_id, data).to_dict(), "Choice updated")

    @endpoint("/<item_id>/customization-groups/<group_id>/choices/<choice_id>", methods=["DELETE"], operation="items.deactivate_choice")
    @Features.require_feature("customization")
    async def deactivate_choice(self, item_id, group_id, choice_id):
        ItemLogic.deactivate_choice(self._item(item_id), group_id, choice_id)
        return await ok({"choice_id": choice_id}, "Choice deactivated")


item_management = ItemHandler()
# Items list their groups in `customization_groups[]`, each marked `library: true`.
ItemHandler.response_schema.presenter = staticmethod(CustomizationLibrary.present)
