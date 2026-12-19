"""
The customization group library (docs/new/CUSTOMIZATION_GROUP_LIBRARY_REQUEST.md): groups that live on their own and are
shared by items and options. A BaseHandler resource over `CustomizationGroup`; mounted at /api/customization-groups.

  list / get / create / update / delete   the standard verbs; delete is soft (`status: "inactive"`). Choices travel inside
                                          the group: on update an entry with a `choice_id` patches that choice, any other is
                                          new, a choice that is not sent stays (deactivate it with `status: "inactive"`).
  GET  /usage/<group_id>                  the items and options that use the group, and whether it is orphaned (no active item).
  POST /duplicate/<group_id>              a private copy (new ids), linked to nothing: for an item that needs a variation.

Which items use a group is set on the item (`PUT /api/items/<id>/customization-groups`, `.../options/<id>/customization-groups`).
Editing a group changes it for every item that uses it; orders already placed keep their snapshot. The tenant feature
`customization` must be on to write.
"""
from src.dao.catalog.customization_group_dao import CustomizationGroupDAO
from src.exceptions import Forbidden, RuleViolation
from src.models.constants import ErrorCode
from src.core.base_handler import BaseHandler, endpoint
from src.models.catalog.customization_group import CustomizationGroup
from src.core.api.lookup import Lookup
from src.core.api.response import created, ok
from src.core.api.schema import Bool, Enum, Int, ListOf, Money, Obj, Str
from src.business_logic.catalog.customization_library import CustomizationLibrary
from src.business_logic.tenant.features import Features

STATUS = Enum(("active", "inactive"))


def _require_customization():
    if not Features.feature_enabled("customization"):
        raise Forbidden("The customization feature is not enabled for this workspace", error_code=ErrorCode.FEATURE_DISABLED)


class CustomizationGroupHandler(BaseHandler):
    blueprint_name = "customization_group_management"
    model = CustomizationGroup
    dao = CustomizationGroupDAO
    field_rules = {
        "name": Str(required=True, allow_blank=False, max_length=200),
        "description": Str(max_length=2000, nullable=True),
        "type": Enum(("slot_fill", "multi_select")),
        "is_required": Bool(),
        "min_quantity_per_choice": Int(min=1, coerce=True),
        "max_quantity_per_choice": Int(min=1, coerce=True, nullable=True),
        "sort_order": Int(min=0, coerce=True),
        "status": STATUS,
        "choices": ListOf(Obj(choice_id=Str(max_length=64, nullable=True), name=Str(required=True, allow_blank=False, max_length=200),
                              price_modifier=Money(nullable=True), sort_order=Int(min=0, coerce=True), status=STATUS)),
    }
    searchable = ("name", "description")
    filters = ("status",)
    sortable = ("sort_order", "name", "status")
    default_sort = ("sort_order", "name")
    exposes = ("list", "get", "create", "update", "delete")
    lookups = {"status": Lookup(values=STATUS.allowed)}
    deleted_status = "inactive"
    label = "Customization group"
    resource = "customization groups"

    # ----- hooks ------------------------------------------------------------------------------------

    def build(self, data):
        _require_customization()
        group = super().build(data)
        self._check(group)
        return group

    def apply(self, group, data):
        _require_customization()
        choices = data.get("choices")
        super().apply(group, {k: v for k, v in data.items() if k != "choices"})
        if choices is not None:
            group.choices = CustomizationLibrary.merge_choices(group.choices, choices)
        self._check(group)

    def mark_deleted(self, group):
        _require_customization()
        super().mark_deleted(group)

    @staticmethod
    def _check(group):
        low, high = group.min_quantity_per_choice, group.max_quantity_per_choice
        if low is not None and high is not None and high < low:
            raise RuleViolation("max_quantity_per_choice can't be below min_quantity_per_choice")

    # ----- who uses a group, and copies ---------------------------------------------------------------

    @endpoint("/usage/<group_id>", methods=["GET"], operation="customization_groups.usage")
    async def usage(self, group_id):
        if self.dao.get({"customization_group_id": group_id}) is None:
            return await self._not_found()
        return await ok(CustomizationLibrary.usage(group_id), "Customization group usage retrieved")

    @endpoint("/duplicate/<group_id>", methods=["POST"], operation="customization_groups.duplicate")
    async def duplicate(self, group_id):
        _require_customization()
        source = self.dao.get({"customization_group_id": group_id})
        if source is None:
            return await self._not_found()
        copy = CustomizationLibrary.duplicate(source)
        self.save_audited(copy, "create")
        return await created(self.response_schema.dump(copy), "Customization group duplicated")


customization_group_management = CustomizationGroupHandler()
