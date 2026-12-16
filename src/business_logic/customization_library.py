"""
The customization group library (docs/new/CUSTOMIZATION_GROUP_LIBRARY_REQUEST.md): groups that live on their own and are
shared by items and options.

Where an item's groups come from, in one place (`groups_for`):
  1. the groups the item points at (`Item.customization_group_ids`): offered whatever the option;
  2. the groups the selected option points at (`ItemOption.customization_group_ids`): offered only with that option.
A group reached twice appears once. A group that no longer exists is skipped.

Ordering reads, price and snapshot use this module and nothing else to find a group, so the order logic does not care
where a group is stored. A group that is inactive is still returned (with its status) so validation can refuse it.
"""
from src.dao.customization_group_dao import CustomizationGroupDAO
from src.dao.item_dao import ItemDAO
from src.exceptions import NotFound, ValidationFailed
from src.models.constants import ItemStatus
from src.models.customization_group import CustomizationChoice, CustomizationGroup
from src.utils import audit


def _ids(item, option_id=None) -> list:
    """Library group ids that apply: the item's, then the selected option's (all options' when option_id is None)."""
    found = list(getattr(item, "customization_group_ids", None) or [])
    for option in getattr(item, "options", None) or []:
        if option_id is None or option.option_id == option_id:
            found.extend(getattr(option, "customization_group_ids", None) or [])
    return list(dict.fromkeys(found))


def _option_ids_by_group(item) -> dict:
    """{group_id: [option_id, ...]} for groups an option (and not the item) points at."""
    item_level = set(getattr(item, "customization_group_ids", None) or [])
    out = {}
    for option in getattr(item, "options", None) or []:
        for group_id in getattr(option, "customization_group_ids", None) or []:
            if group_id not in item_level:
                out.setdefault(group_id, []).append(option.option_id)
    return out


def groups_for(item, option_id=None) -> list:
    """Group dicts an order line of this item may use; every option's when option_id is None."""
    wanted = _ids(item, option_id)
    groups = CustomizationGroupDAO.batch_get([{"customization_group_id": i} for i in wanted]) if wanted else []
    by_id = {g.customization_group_id: g for g in groups or []}
    return [by_id[i].to_group_dict() for i in wanted if i in by_id]


def has_groups(item) -> bool:
    return bool(_ids(item))


def present(item, data: dict) -> dict:
    """The item as it leaves the API: `customization_groups` lists its groups, each marked `library: true` and carrying
    `option_ids` (the options it is limited to; empty = every option)."""
    only_for = _option_ids_by_group(item)
    shown = [{**g, "library": True, "option_ids": only_for.get(g["customization_group_id"], [])} for g in groups_for(item)]
    shown.sort(key=lambda g: g.get("sort_order") or 0)
    for group in shown:
        group["choices"].sort(key=lambda c: c.get("sort_order") or 0)
    return {**data, "customization_groups": shown}


# ----- associations --------------------------------------------------------------------------------------------------------

def _existing_groups(group_ids) -> None:
    missing = [i for i in group_ids if CustomizationGroupDAO.get({"customization_group_id": i}) is None]
    if missing:
        raise NotFound(f"Customization group not found: {', '.join(missing)}")


def _changed(current: list, group_ids: list, action: str) -> list:
    if action == "set":
        return list(dict.fromkeys(group_ids))
    if action == "add":
        return list(dict.fromkeys([*current, *group_ids]))
    if action == "remove":
        return [i for i in current if i not in set(group_ids)]
    raise ValidationFailed("action must be add, remove or set")


def associate(item, group_ids: list, action: str = "add", option_id: str = None):
    """Point the item (or one of its options) at library groups; `set` replaces the list. The item is saved with its audit event."""
    if action != "remove":
        _existing_groups(group_ids)
    before = audit.snapshot(item)
    if option_id is None:
        item.customization_group_ids = _changed(item.customization_group_ids, group_ids, action)
    else:
        option = next((o for o in item.options if o.option_id == option_id), None)
        if option is None:
            raise NotFound("Option not found")
        option.customization_group_ids = _changed(option.customization_group_ids, group_ids, action)
        item.options = list(item.options)
    audit.save_changed(ItemDAO, item, before, "item", item.item_id)
    return item


# ----- who uses a group ----------------------------------------------------------------------------------------------------

def usage(group_id: str) -> dict:
    """Items and options pointing at a group, and whether it is orphaned (no active item uses it). Reads every item once."""
    uses = []
    for item in ItemDAO.scan():
        via_item = group_id in (item.customization_group_ids or [])
        via_options = [o.option_id for o in item.options if group_id in (o.customization_group_ids or [])]
        if via_item or via_options:
            uses.append({"item_id": item.item_id, "name": item.name, "status": item.status,
                         "all_options": via_item, "option_ids": via_options})
    return {"customization_group_id": group_id, "used_by": uses,
            "orphaned": not any(u["status"] == ItemStatus.ACTIVE for u in uses)}


# ----- editing a library group ---------------------------------------------------------------------------------------------

def merge_choices(current: list, entries: list) -> list:
    """The group's choices after an edit that sends `entries`: an entry with the id of an existing choice patches it, any
    other is new. A choice that is not sent stays (deactivate it with status "inactive": orders may snapshot it)."""
    by_id = {c.choice_id: c for c in current}
    result = list(current)
    for entry in entries:
        existing = by_id.get(entry.get("choice_id"))
        if existing is not None:
            for name, value in entry.items():
                if name != "choice_id" and value is not None:
                    setattr(existing, name, value)
        else:
            result.append(CustomizationChoice.from_dict({**entry, "choice_id": None, "status": entry.get("status") or "active"}))
    return result


def duplicate(group, name: str = None):
    """A private copy of a library group (new ids for the group and every choice), linked to nothing yet."""
    data = group.to_group_dict()
    data.update(customization_group_id=None, name=name or f"{group.name} (copy)", description=group.description,
                choices=[{**c, "choice_id": None} for c in data["choices"]])
    return CustomizationGroup.from_dict(data)


# ----- groups sent inline with an item ------------------------------------------------------------------------------------

def create_inline(entries: list) -> list:
    """Create a group for each `customization_groups[]` entry sent with an item (the shape the older consoles post) and
    return the new ids, for the caller to add to the item's `customization_group_ids`."""
    ids = []
    for entry in entries or []:
        if not isinstance(entry, dict) or not str(entry.get("name") or "").strip():
            raise ValidationFailed("Each customization group needs a name")
        group = CustomizationGroup.from_dict({**entry, "customization_group_id": None, "status": entry.get("status") or "active"})
        low, high = group.min_quantity_per_choice, group.max_quantity_per_choice
        if low is not None and high is not None and high < low:
            raise ValidationFailed("max_quantity_per_choice can't be below min_quantity_per_choice")
        audit.save(CustomizationGroupDAO, group, audit.AuditType.RECORD_CREATED, "customization_group", group.customization_group_id,
                   [audit.change("name", None, group.name)])
        ids.append(group.customization_group_id)
    return ids
