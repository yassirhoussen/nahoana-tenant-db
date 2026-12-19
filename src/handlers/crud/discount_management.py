"""
Discounts: the second handler on BaseHandler (docs/new/DISCOUNT_BASE_HANDLER.md).

Every standard route (list, get/find, create, update, delete, purge, bulk create/update/upsert/delete) and every
schema comes from BaseHandler and the Discount model (docs/new/BASE_HANDLER.md). What is specific to discounts:
the field rules, the cross-field checks (scope needs its target, the end is after the start, a percentage is at
most 100, a code is unique), the status route and the storefront's code lookup.
Mounted at /api/discounts (and /api/v1/discounts) from src/config/route_manifest.json.

URLs are those of the handler this replaces; the ones the standard verbs don't produce are aliases:
  POST /activate/<id>, POST /deactivate/<id>   -> aliases of  PUT|POST /update/<id>/status/<status>
  GET  /search?...                              -> alias of    GET /list?...   (same filters)
  GET  /lookup?code=<code>                      -> alias of    GET /code/<value> (storefront; the value is `?code=`;
                                                   unlike /code/<value> it answers 410 for an inactive or expired discount)
What changes for a caller:
  - a body with a field the API doesn't know is refused (400 VALIDATION_FAILED, per-field `errors[]`);
  - create answers 201 as before; description, start/end, value and the scope's target are checked up front
    (a missing value used to be a 500);
  - DELETE /delete/<id> is now a soft delete (`status` becomes "deleted"); DELETE /purge/<id> removes the row (ADMIN);
  - activate/deactivate now write "active"/"inactive" (they wrote "ACTIVE"/"INACTIVE", which `is_active` never
    matched, so a discount activated that way was never applied);
  - two discounts of one tenant can't share a code (409);
  - reads need MANAGER (`GET /id/<id>` was VIEWER); `GET /search` really works (it called a DAO method that didn't exist).
"""
from quart import request

from src.dao.catalog.discount_dao import DiscountDAO
from src.exceptions import Conflict, Gone, ValidationFailed
from src.core.base_handler import BaseHandler, endpoint
from src.models.constants import DiscountApplyType, DiscountScope, DiscountStatus, DiscountType
from src.models.catalog.discount import Discount
from src.core.api.lookup import Lookup
from src.core.api.nh_blueprint import Alias
from src.core.api.response import error_response, ok
from src.core.api.schema import DateTime, Enum, Int, Money, Str, StrList

STATUS = Enum(DiscountStatus)
SETTABLE_STATUSES = (DiscountStatus.ACTIVE, DiscountStatus.INACTIVE, DiscountStatus.SUSPENDED, DiscountStatus.CANCELED)


class DiscountHandler(BaseHandler):
    blueprint_name = "discount_management"
    model = Discount
    dao = DiscountDAO
    field_rules = {
        "name": Str(required=True, allow_blank=False, max_length=120),
        "description": Str(required=True, allow_blank=False, max_length=2000),
        "start_datetime": DateTime(required=True),
        "end_datetime": DateTime(required=True),
        "discount_value": Money(required=True, min=0),
        "type": Enum(DiscountType),
        "scope": Enum(DiscountScope, required=True),
        "status": STATUS,
        "min_quantity": Int(min=0, coerce=True),
        "item_id": Str(max_length=64),
        "category_id": Str(max_length=64),
        "associated_item_ids": StrList(max_items=200, max_length=64),
        "code": Str(allow_blank=False, max_length=64),
        "discountApplyType": Enum(DiscountApplyType),
    }
    searchable = ("code", "name")
    filters = ("status", "type", "scope", "code", "name")
    sortable = ("name", "start_datetime", "end_datetime", "status")
    default_sort = ("name",)
    exposes = ("list", "get", "create", "update", "delete", "purge", "bulk_create", "bulk_update", "bulk_upsert", "bulk_delete")
    upsert_key = "code"                      # bulk-upsert matches on the (unique) code
    lookups = {
        "code": Lookup(index="CodeIndex", unique=True),
        "status": Lookup(values=STATUS.allowed),
    }
    read_role = "MANAGER"                    # as the list, search and lookup routes were; `GET /id/<id>` was VIEWER
    label = "Discount"
    resource = "discounts"

    # ----- rules across fields and records --------------------------------------------------------

    def build(self, data):
        discount = super().build(data)
        self.check(discount)
        return discount

    def apply(self, record, data):
        super().apply(record, data)
        self.check(record)                   # the record as it will be saved, so a patch can't leave it inconsistent

    def check(self, discount):
        """Raise ValidationFailed / Conflict when the discount as a whole isn't valid."""
        if discount.scope == DiscountScope.ITEM and not discount.item_id:
            raise ValidationFailed("item_id is required for a discount with scope 'item'")
        if discount.scope == DiscountScope.CATEGORY and not discount.category_id:
            raise ValidationFailed("category_id is required for a discount with scope 'category'")
        if discount.scope == DiscountScope.ASSOCIATED_ITEMS and not discount.associated_item_ids:
            raise ValidationFailed("associated_item_ids is required for a discount with scope 'associated_items'")
        if discount.start_datetime is None or discount.end_datetime is None or discount.end_datetime <= discount.start_datetime:
            raise ValidationFailed("end_datetime must be after start_datetime")
        if discount.type == DiscountType.PERCENT and discount.discount_value > 100:
            raise ValidationFailed("discount_value is a percentage: at most 100")
        for other in self.dao.get_by_secondary_key("CodeIndex", "code", discount.code) or []:
            if other.discount_id != discount.discount_id:
                raise Conflict(f"The code {discount.code!r} is already used by another discount")

    # ----- other URLs of the standard read ---------------------------------------------------------

    def _find_aliases(self):
        """`/search` was a second list: the same filters, now through /list's."""
        return [*super()._find_aliases(),
                Alias("/search", {"field": None, "value": None}, operation="discounts.search"),
                Alias("/lookup", {"field": "code"}, ecom=True, operation="discounts.lookup")]    # `?code=<value>`: see check_found

    # ----- the storefront's code lookup ------------------------------------------------------------

    def check_found(self, discount):
        """`GET /lookup?code=` answers only a discount that can be applied right now (410 otherwise); `/code/<value>` shows any."""
        if request.url_rule.rule.endswith("/lookup") and not discount.is_active:
            raise Gone("Discount code is inactive or has expired")

    # ----- status ---------------------------------------------------------------------------------

    @endpoint("/update/<discount_id>/status/<status>", methods=["PUT", "POST"], operation="discounts.set_status",
              aliases=[Alias("/activate/<discount_id>", {"status": DiscountStatus.ACTIVE}),
                       Alias("/deactivate/<discount_id>", {"status": DiscountStatus.INACTIVE})])
    async def set_status(self, discount_id, status):
        if status not in SETTABLE_STATUSES:
            return await error_response(f"Invalid status: one of {', '.join(SETTABLE_STATUSES)}", 400)
        discount = self.dao.get({"discount_id": discount_id})
        if not discount:
            return await self._not_found()
        if discount.status == DiscountStatus.DELETED:
            return await error_response("Cannot change the status of a deleted discount", 400)
        before = self.audit_snapshot(discount)
        discount.status = status
        self.save_audited(discount, "update", before)
        return await ok(self.response_schema.dump(discount), "Discount status updated successfully")


discount_management = DiscountHandler()
