"""
Item rules beyond one record (docs/new/ITEM_HANDLER.md): the append-to-end `sort_order` defaults, an item's embedded
components (options, sizes, images), associated items, status changes, and customization groups / choices. Handlers
parse and answer; nothing here knows `request` or `g`.
"""
from src.dao.catalog.category_dao import CategoryDAO
from src.dao.catalog.customization_group_dao import CustomizationGroupDAO
from src.dao.catalog.item_dao import ItemDAO
from src.exceptions import NotFound, RuleViolation, ValidationFailed
from src.models.constants import ItemStatus
from src.models.catalog.customization_group import CustomizationChoice, CustomizationGroup
from src.services import audit
from src.services.audit import AuditType
from src.core.api.schema import Obj
from src.core.base_logic import BaseLogic
from src.business_logic.catalog.customization_library import CustomizationLibrary
from src.business_logic.tenant.features import Features
from src.business_logic.constants import NULLISH
from src.core.api.schema import Bool, Enum, Int, Money, Str
from src.models.catalog.item import ItemImage, ItemOption, ItemSize
STATUS = Enum(ItemStatus)

COMPONENTS = {
    "options": (ItemOption, "option_id", {
        "option_id": Str(max_length=64), "name": Str(max_length=200), "price": Money(min=0, nullable=True), "price_range": Str(max_length=40),
        "status": Str(), "bundle_available": Bool(), "bundle_price": Money(min=0, nullable=True), "capacity": Int(min=1, coerce=True, nullable=True),
        "sort_order": Int(min=0, coerce=True, nullable=True)}),
    "sizes": (ItemSize, "size_id", {
        "size_id": Str(max_length=64), "name": Str(max_length=200), "size": Int(min=0, coerce=True, nullable=True), "price": Money(min=0, nullable=True),
        "status": Str(), "bundle_available": Bool(), "bundle_price": Money(min=0, nullable=True)}),
    "images": (ItemImage, "image_id", {
        "image_id": Str(max_length=64), "url": Str(max_length=2000), "image_buffer": Str(nullable=True), "sort_order": Int(min=0, coerce=True, nullable=True),
        "status": Str()}),
}


# ----- audit: every change to an item (not only the standard verbs) leaves a record_updated event -------------------------


class ItemLogic(BaseLogic):
    """Item rules beyond one record (docs/new/ITEM_HANDLER.md)."""

    dao = ItemDAO
    label = "Item"

    @classmethod
    def _snap(cls, item) -> dict:
        return audit.snapshot(item)

    @classmethod
    def _save(cls, item, before):
        """Save the item with its audit event (what changed since `before`), one transaction."""
        return audit.save_changed(ItemDAO, item, before, "item", item.item_id)

    # ----- sort order: append to the end, scoped as the model says ---------------------------------------------------------

    @classmethod
    def items_of(cls, category_id) -> list:
        """Every item that belongs to a category, as its primary or as one of its extra categories."""
        return [i for i in ItemDAO.scan() if i.in_category(category_id)] if category_id else []

    @classmethod
    def next_sort_order(cls, category_id, scope=None) -> int:
        """
        max(position) + 1 among the items of one category (0 when none is set). An item's position is its own inside that
        category (`Item.position_in`), so one item can sit at different places in the categories it belongs to. `scope` (a dict
        that lives for one bulk request) remembers the next value per category, so a bulk create reads each category once and
        numbers its rows in order.
        """
        if scope is not None and category_id in scope:
            scope[category_id] += 1
            return scope[category_id] - 1
        existing = [p for p in (i.position_in(category_id) for i in cls.items_of(category_id)) if p is not None]
        value = (max(existing) + 1) if existing else 0
        if scope is not None:
            scope[category_id] = value + 1
        return value

    @classmethod
    def check_categories(cls, category_ids) -> None:
        """Every category an item is put in must exist (404 naming the first that does not)."""
        for category_id in category_ids or []:
            if not category_id:                  # no category given (the field is optional)
                continue
            if CategoryDAO.get({"category_id": category_id}) is None:
                raise NotFound(f"Category not found: {category_id}")

    @classmethod
    def ensure_multi_category(cls, before: list, after: list) -> None:
        """More than one category for an item needs the `multi_category` feature; an item already in several keeps them (only a change is refused)."""
        if len(after) > 1 and list(after) != list(before):
            Features.ensure_feature("multi_category", "Putting an item in more than one category is not enabled for this workspace")

    @classmethod
    def fill_positions(cls, item, scope=None) -> None:
        """Give each extra category the item has no position in yet the next number of that category (append to the end)."""
        for extra in item.extra_categories:
            if extra.sort_order is None:
                extra.sort_order = cls.next_sort_order(extra.category_id, scope)
        item.extra_categories = list(item.extra_categories)

    @classmethod
    def append_option_sort_order(cls, options, new=None) -> None:
        """
        Give every option in `new` (default: all of `options`) that has no sort_order the next number after the highest in
        `options` (an option's order only matters among its own item's options).
        """
        base = [o.sort_order for o in options if o.sort_order is not None and (new is None or o not in new)]
        following = (max(base) + 1) if base else 0
        for option in (options if new is None else new):
            if option.sort_order is None:
                option.sort_order = following
                following += 1

    # ----- components: options, sizes, images ------------------------------------------------------------------------------------

    @classmethod
    def _status(cls, entry: dict) -> str:
        """Only "active" (any case) is active; anything else, or nothing, is inactive: the long-standing rule."""
        return ItemStatus.ACTIVE if str(entry.get("status", "")).strip().lower() == "active" else ItemStatus.INACTIVE

    @classmethod
    def _clean(cls, kind: str, entry) -> dict:
        """One component entry, validated against that component's fields (an unknown key or a bad value is a 400)."""
        if not isinstance(entry, dict):
            raise ValidationFailed(f"each {kind[:-1]} must be an object")
        fields = COMPONENTS[kind][2]
        try:
            cleaned = Obj(**fields).read(entry)
        except Exception as e:  # noqa: BLE001 - FieldValueError, reported as the request's mistake
            raise ValidationFailed(f"{kind[:-1]}: {e}") from None
        cleaned["status"] = cls._status(cleaned)
        return cleaned

    @classmethod
    def _existing(cls, item, kind):
        return list(getattr(item, kind) or [])

    @classmethod
    def add_components(cls, item, kind: str, entries: list):
        """Append new components (each gets its own id; options take the next sort_order). Returns the item."""
        before = cls._snap(item)
        model, key, _ = COMPONENTS[kind]
        existing = cls._existing(item, kind)
        added = []
        for entry in entries:
            clean = cls._clean(kind, entry)
            if not clean.get(key):
                clean[key] = model.generate_object_id()
            added.append(model.from_dict(clean))
        if kind == "options":
            ItemLogic.append_option_sort_order(existing + added, new=added)
        setattr(item, kind, existing + added)
        cls._save(item, before)
        return item

    @classmethod
    def upsert_components(cls, item, kind: str, entries: list):
        """
        Replace the item's list of `kind` with `entries`: an entry whose id matches an existing component patches it, any
        other is new (and gets an id); components missing from `entries` are dropped. Empty rows and null-ish values are
        skipped, as the console sends blank form rows.
        """
        before = cls._snap(item)
        model, key, _ = COMPONENTS[kind]
        existing = {getattr(o, key): o for o in cls._existing(item, kind) if getattr(o, key, None)}
        base = [o.sort_order for o in existing.values() if kind == "options" and o.sort_order is not None]
        following = (max(base) + 1) if base else 0
        result = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            row = {k: v for k, v in entry.items() if v not in NULLISH}
            if not row:
                continue
            clean = cls._clean(kind, row)
            if not clean.get(key):
                clean[key] = model.generate_object_id()
            current = existing.get(clean[key])
            if current is not None:
                for name, value in clean.items():
                    setattr(current, name, value)
                result.append(current)
                continue
            fresh = model.from_dict(clean)
            if kind == "options" and fresh.sort_order is None:
                fresh.sort_order, following = following, following + 1
            result.append(fresh)
        setattr(item, kind, result)
        cls._save(item, before)
        return item

    @classmethod
    def deactivate_component(cls, item, kind: str, component_id: str):
        before = cls._snap(item)
        model, key, _ = COMPONENTS[kind]
        components = cls._existing(item, kind)
        target = next((c for c in components if getattr(c, key, None) == component_id), None)
        if target is None:
            raise NotFound(f"{model.__name__} with id {component_id} not found")
        target.status = ItemStatus.INACTIVE
        setattr(item, kind, components)
        cls._save(item, before)
        return item

    # ----- associated items, category, status ------------------------------------------------------------------------------------

    @classmethod
    def update_associated(cls, item, ids: list, action: str):
        before = cls._snap(item)
        if action == "add":
            for associated in ids:
                if associated not in item.related_items:
                    item.related_items.append(associated)
        else:
            item.related_items = [i for i in item.related_items if i not in ids]
        cls._save(item, before)
        return item

    @classmethod
    def set_status(cls, item, status: str):
        """Active / inactive / archived / deleted; a deleted, suspended or archived item can't be changed."""
        before = cls._snap(item)
        if item.status in (ItemStatus.DELETED, ItemStatus.SUSPENDED, ItemStatus.ARCHIVED):
            raise ValidationFailed("Cannot update status of a deleted item")
        item.status = status
        cls._save(item, before)
        return item

    @classmethod
    def move_to_category(cls, item_ids: list, category_id: str = None, category_ids: list = None, action: str = None) -> list:
        """
        Every item changes or none does: all are found first (404 naming the first missing one).
        Legacy body (`category_id` only, no action): the item moves to that one category (any other membership is dropped).
        With `category_ids` and `action`: `add` puts the item in more categories, `remove` takes it out of some, `set` replaces
        its categories; an item must stay in at least one.
        """
        items = []
        for item_id in item_ids:
            item = ItemDAO.get({"item_id": item_id})
            if not item:
                raise NotFound(f"Item with ID {item_id} not found")
            items.append(item)
        if action is None:
            if not category_id:
                raise ValidationFailed("category_id is required")
            cls.check_categories([category_id])
        else:
            if not category_ids:
                raise ValidationFailed("category_ids is required with an action")
            if action != "remove":
                cls.check_categories(category_ids)
        plans = []
        for item in items:
            if action is None:
                plans.append([category_id])
            elif action == "add":
                plans.append(list(dict.fromkeys([*item.category_ids, *category_ids])))
            elif action == "set":
                plans.append(list(dict.fromkeys(category_ids)))
            elif action == "remove":
                left = [c for c in item.category_ids if c not in set(category_ids)]
                if not left:
                    raise ValidationFailed(f"Item {item.item_id} would be left in no category")
                plans.append(left)
            else:
                raise ValidationFailed("action must be add, remove or set")
        scope = {}
        for item, plan in zip(items, plans):
            before = cls._snap(item)
            cls.ensure_multi_category(item.category_ids, plan)
            if action is None:
                item.category_id = category_id
                item.extra_categories = []
            else:
                item.category_ids = plan
            cls.fill_positions(item, scope)
            cls._save(item, before)
        return items

    @classmethod
    def available_associated(cls, item) -> list:
        """The active items this item is associated with (an association whose item is gone is skipped)."""
        found = [ItemDAO.get({"item_id": i}) for i in item.related_items]
        return [i for i in found if i is not None and i.status == ItemStatus.ACTIVE]

    # ----- customization groups and choices --------------------------------------------------------------------------------------

    @classmethod
    def _group(cls, item, group_id) -> CustomizationGroup:
        """A group the item (or one of its options) points at. Editing it edits the shared record, for every item that uses it."""
        group = CustomizationGroupDAO.get({"customization_group_id": group_id}) if group_id in CustomizationLibrary._ids(item) else None
        if group is None:
            raise NotFound("Customization group not found")
        return group

    @classmethod
    def _snap_of(cls, item, group) -> dict:
        return audit.snapshot(group)

    @classmethod
    def _save_of(cls, item, group, before):
        """Save the shared group with its own audit event."""
        return audit.save_changed(CustomizationGroupDAO, group, before, "customization_group", group.customization_group_id)

    @classmethod
    def _choice(cls, group, choice_id) -> CustomizationChoice:
        choice = next((c for c in group.choices if c.choice_id == choice_id), None)
        if choice is None:
            raise NotFound("Choice not found")
        return choice

    @classmethod
    def _item(cls, item_id):
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            raise NotFound("Item not found")
        return item

    @classmethod
    def load_item(cls, item_id):
        return cls._item(item_id)

    @classmethod
    def groups_sorted(cls, item) -> list:
        """Groups ascending by sort_order, each group's choices too (read-side ordering)."""
        out = CustomizationLibrary.present(item, {})["customization_groups"]
        out.sort(key=lambda g: g.get("sort_order") or 0)
        for group in out:
            group["choices"].sort(key=lambda c: c.get("sort_order") or 0)
        return out

    @classmethod
    def new_choice(cls, entry: dict) -> CustomizationChoice:
        return CustomizationChoice(name=entry.get("name"), price_modifier=entry.get("price_modifier", "0.00"),
                                   sort_order=entry.get("sort_order", 0), status=entry.get("status") or "active")

    @classmethod
    def create_group(cls, item, data: dict) -> CustomizationGroup:
        """Create a group and point the item at it. The group is a library record from now on (other items can use it too)."""
        group = CustomizationGroup(
            name=data["name"], type=data.get("type", "slot_fill"), is_required=data.get("is_required", True),
            min_quantity_per_choice=data.get("min_quantity_per_choice", 1), max_quantity_per_choice=data.get("max_quantity_per_choice"),
            sort_order=data.get("sort_order", 0), status="active", choices=[cls.new_choice({**c, "status": "active"}) for c in data.get("choices") or []])
        cls.check_group(group)
        audit.save(CustomizationGroupDAO, group, AuditType.RECORD_CREATED, "customization_group", group.customization_group_id,
                   [audit.change("name", None, group.name)])
        CustomizationLibrary.associate(item, [group.customization_group_id], "add")
        return group

    @classmethod
    def check_group(cls, group) -> None:
        low, high = group.min_quantity_per_choice, group.max_quantity_per_choice
        if low is not None and high is not None and high < low:
            raise RuleViolation("max_quantity_per_choice can't be below min_quantity_per_choice")

    @classmethod
    def update_group(cls, item, group_id: str, data: dict) -> CustomizationGroup:
        group = cls._group(item, group_id)
        before = cls._snap_of(item, group)
        for name, value in data.items():
            if name not in ("customization_group_id", "choices", "library", "option_ids"):   # immutable here (choices have their own routes)
                setattr(group, name, value)
        cls.check_group(group)
        cls._save_of(item, group, before)
        return group

    @classmethod
    def deactivate_group(cls, item, group_id: str) -> None:
        group = cls._group(item, group_id)
        before = cls._snap_of(item, group)
        group.status = "inactive"
        cls._save_of(item, group, before)

    @classmethod
    def add_choices(cls, item, group_id: str, entries: list) -> list:
        group = cls._group(item, group_id)
        before = cls._snap_of(item, group)
        added = [cls.new_choice({**e, "status": "active"}) for e in entries]
        group.choices = [*group.choices, *added]
        cls._save_of(item, group, before)
        return [c.to_dict() for c in added]

    @classmethod
    def update_choice(cls, item, group_id: str, choice_id: str, data: dict) -> CustomizationChoice:
        group = cls._group(item, group_id)
        before = cls._snap_of(item, group)
        choice = cls._choice(group, choice_id)
        for name, value in data.items():
            if name != "choice_id":
                setattr(choice, name, value)
        cls._save_of(item, group, before)
        return choice

    @classmethod
    def bulk_update_choices(cls, item, group_id: str, entries: list, problems: list) -> dict:
        """
        Patch or create several choices in ONE write. An entry with a `choice_id` of an existing choice patches it; no id (or
        "new") creates one; an unknown id or a bad entry is reported in `errors` and the others still go through.
        """
        group = cls._group(item, group_id)
        before = cls._snap_of(item, group)
        by_id = {c.choice_id: c for c in group.choices}
        updated, created, errors = [], [], list(problems)
        for entry in entries:
            choice_id = entry.get("choice_id")
            if not choice_id or choice_id == "new":
                if not entry.get("name"):
                    errors.append({"entry": entry, "error": "name is required for new choices"})
                    continue
                choice = cls.new_choice(entry)
                group.choices = [*group.choices, choice]
                created.append(choice.to_dict())
            elif choice_id in by_id:
                for name, value in entry.items():
                    if name != "choice_id":
                        setattr(by_id[choice_id], name, value)
                updated.append(by_id[choice_id].to_dict())
            else:
                errors.append({"choice_id": choice_id, "error": "Choice not found"})
        cls._save_of(item, group, before)
        return {"updated": updated, "created": created, "errors": errors}

    @classmethod
    def deactivate_choice(cls, item, group_id: str, choice_id: str) -> None:
        group = cls._group(item, group_id)
        before = cls._snap_of(item, group)
        cls._choice(group, choice_id).status = "inactive"
        cls._save_of(item, group, before)
