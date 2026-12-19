"""
Categories: the first handler on BaseHandler (docs/new/CATEGORY_BASE_HANDLER.md).

Every standard route (list, get/find, create, update, delete, purge, bulk create/update/upsert/delete) and every
schema comes from BaseHandler and the Category model (docs/new/BASE_HANDLER.md). What is specific to categories:
the field limits, the append-to-end `sort_order` default, the purge guard, and two extra routes.
Mounted at /api/categories (and /api/v1/categories) from src/config/route_manifest.json, which also lists
which of its reads are `cacheable`.

URLs, roles and rules are those of the handler this replaces. What changes for a caller:
  - a body with a field the API doesn't know is refused (400 VALIDATION_FAILED, per-field `errors[]`),
    where it used to be set on the record unchecked;
  - create answers 201 (it answered 200); records no longer carry `tenant_id`;
  - `status` must be one of CategoryStatus, `name` is required and not blank on create.
"""
from quart import g

from src.dao.catalog.category_dao import CategoryDAO
from src.core.base_handler import BaseHandler, endpoint
from src.exceptions import Conflict
from src.handlers.crud.item_management import GroupLinks, item_management
from src.core.api.request_schema import parse_body
from src.models.catalog.category import Category
from src.models.constants import CategoryStatus
from src.core.api.lookup import Lookup
from src.core.api.response import error_response, ok
from src.core.api.schema import Enum, Int, Str
from src.business_logic.catalog.customization_library import CustomizationLibrary
from src.business_logic.catalog.item_logic import ItemLogic
from src.business_logic.tenant.features import Features

# What differs from the standard schemas derived from the Category model (src/core/model_helpers/model_schema.py): the
# constraints. `name`/`description`/`status`/`sort_order` are strings and a number, so only limits, the status
# set and the sort_order feature are stated; the output schema (every field, `tenant_id` hidden) is entirely derived.
STATUS = Enum(CategoryStatus)


class CategoryHandler(BaseHandler):
    blueprint_name = "category_management"
    model = Category
    dao = CategoryDAO
    field_rules = {
        "name": Str(required=True, allow_blank=False, max_length=120),
        "description": Str(max_length=2000),
        "status": STATUS,
        # Ignored (dropped) when the tenant has the sort_order feature off. coerce: the console posts form values.
        "sort_order": Int(min=0, coerce=True, feature="sort_order", when_disabled="ignore"),
    }
    # bulk-update is the reorder tool: sort_order is refused, not ignored, when the tenant has the feature off.
    bulk_update_rules = {"sort_order": Int(min=0, coerce=True, feature="sort_order", when_disabled="refuse")}
    searchable = ("name", "description")
    filters = ("status",)
    sortable = ("sort_order", "name", "status")
    default_sort = ("sort_order", "name")
    exposes = ("list", "get", "create", "update", "delete", "purge", "bulk_create", "bulk_update", "bulk_upsert", "bulk_delete")
    upsert_key = "name"                     # bulk-upsert matches on the (unique) name
    lookups = {
        "name": Lookup(index="NameIndex", unique=True),                                  # the cached list, else the NameIndex
        "status": Lookup(aliases=("/list/status/<value>",), values=STATUS.allowed),
    }
    readonly = ("customization_group_ids",)        # changed only through PUT /<id>/customization-groups
    ecom_verbs = ("list",)                  # the storefront key lists categories, as before
    label = "Category"
    resource = "categories"

    # ----- hooks ----------------------------------------------------------------------------------

    def build(self, data):
        category = super().build(data)
        if category.sort_order is None:
            category.sort_order = self.next_sort_order()
        return category

    def before_purge(self, category):
        """A category that still has items can't be removed (soft delete it instead)."""
        if ItemLogic.items_of(category.category_id):
            raise Conflict("This category still has items: move or remove them first, or delete it instead of purging it")

    def next_sort_order(self):
        """
        Append-to-end default: max(sort_order) + 1 across the tenant's categories, 0 if none is set. Inside a
        bulk request the table is read once and the next values counted from there (`g.bulk_scope`).
        """
        scope = g.get("bulk_scope")
        if scope is not None and "next_sort_order" in scope:
            scope["next_sort_order"] += 1
            return scope["next_sort_order"] - 1
        existing = [c.sort_order for c in self.dao.scan() if c.sort_order is not None]
        value = (max(existing) + 1) if existing else 0
        if scope is not None:
            scope["next_sort_order"] = value + 1
        return value

    # ----- extra reads ----------------------------------------------------------------------------

    @endpoint("/list/category/<category_id>", methods=["GET"], operation="categories.items")
    async def items_in(self, category_id):
        """The items of a category: the item handler's `/list/category/<id>` (a category name works too)."""
        return await item_management._find_view(field="category_id", value=category_id)

    # ----- status -----------------------------------------------------------------------------------

    @endpoint("/<category_id>/customization-groups", methods=["PUT"], operation="categories.link_groups")
    @Features.require_feature("customization")
    async def link_groups(self, category_id):
        """Offer library groups on every item of this category (`action`: add, remove or set; default add). An item can opt out."""
        category = self.dao.get({"category_id": category_id})
        if not category:
            return await self._not_found()
        data = await parse_body(GroupLinks)
        CustomizationLibrary.associate_category(category, data["group_ids"], data.get("action", "add"))
        return await ok(self.response_schema.dump(category), "Customization groups updated")

    @endpoint("/update/<category_id>/status/<status>", methods=["PUT", "POST"], operation="categories.set_status")
    async def set_status(self, category_id, status):
        category = self.dao.get({"category_id": category_id})
        if not category:
            return await self._not_found()
        if category.status in (CategoryStatus.DELETED, CategoryStatus.ARCHIVED):
            return await error_response("Cannot change status of deleted or archived category", 400)
        if status not in (CategoryStatus.ACTIVE, CategoryStatus.INACTIVE, CategoryStatus.DELETED):
            return await error_response("Invalid status", 400)
        before = self.audit_snapshot(category)
        category.status = status
        self.save_audited(category, "update", before)
        return await ok(self.response_schema.dump(category), "Category status updated successfully")


category_management = CategoryHandler()
