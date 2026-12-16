"""
Physical stock counts and the sign-off of their discrepancies (tenant feature `inventory`; docs/INVENTORY_STOCK_COUNT_REQUEST.md).
Mounted at /api/inventory/counts.

  GET  /list?status=open|closed&counted_by=&limit=&cursor=   newest first
  GET  /id/<count_id>
  POST /create                  {counted_at?, note?, lines: [{item_id, option_id, counted}]}      records who counted, when, and each difference
  POST /resolve/<count_id>      {resolutions: [{item_id, option_id, decision, note}]}             signs off discrepancies (signed-in staff only)

With the feature off, every route answers 403 FEATURE_DISABLED.
"""
from quart import request

from src.business_logic import stock_count_logic
from src.dao.stock_count_dao import StockCountDAO
from src.handlers.base_handler import BaseHandler, endpoint
from src.models.constants import CountDecision
from src.models.stock_count import StockCount
from src.utils.caller import Caller
from src.utils.features import ensure_feature
from src.utils.request_schema import parse_body
from src.utils.response import created, ok
from src.utils.schema import Enum, Int, ListOf, Obj, Schema, Str


class CountBody(Schema):
    counted_at = Str(max_length=40, nullable=True)       # when the counting was done (ISO 8601); defaults to now, never in the future
    note = Str(max_length=500, nullable=True)
    lines = ListOf(Obj(item_id=Str(required=True, allow_blank=False, max_length=64), option_id=Str(required=True, allow_blank=False, max_length=64),
                       counted=Int(required=True, coerce=True, min=0)), required=True, max_items=stock_count_logic.MAX_LINES)


class ResolveBody(Schema):
    resolutions = ListOf(Obj(item_id=Str(required=True, allow_blank=False, max_length=64), option_id=Str(required=True, allow_blank=False, max_length=64),
                             decision=Enum(CountDecision.ALL, required=True), note=Str(required=True, allow_blank=False, max_length=500)),
                         required=True, max_items=stock_count_logic.MAX_LINES)


class InventoryCountHandler(BaseHandler):
    blueprint_name = "inventory_count_management"
    model = StockCount
    dao = StockCountDAO
    searchable = ("count_id", "note", "counted_by")
    filters = ("counted_by",)
    sortable = ("created_at", "counted_at")
    default_sort = ()
    list_params = ("status",)
    exposes = ("list", "get")
    label = "Stock count"
    resource = "stock counts"

    def records(self):
        ensure_feature("inventory", "Inventory management is not enabled for this workspace")
        return super().records()

    def check_found(self, record):
        ensure_feature("inventory", "Inventory management is not enabled for this workspace")

    async def list_records(self, query):
        status = (request.args.get("status") or "").strip()
        rows = sorted(self.records(), key=lambda c: str(c.created_at), reverse=True)
        if status:
            rows = [c for c in rows if c.status == status]
        return await self._page(rows, query)

    @endpoint("/create", methods=["POST"], operation="inventory_counts.create")
    async def create_count(self):
        """Record a count: the system's figure is read per option now; each difference is a discrepancy awaiting sign-off."""
        data = await parse_body(CountBody)
        user = Caller.current().user
        actor = getattr(user, "user_id", None) or "api-key"
        count = stock_count_logic.create_count(data["lines"], data.get("note"), data.get("counted_at"), actor)
        return await created(count.to_dict(), "Stock count recorded")

    @endpoint("/resolve/<count_id>", methods=["POST"], operation="inventory_counts.resolve")
    async def resolve_count(self, count_id):
        """Sign off discrepancies with a decision each; every decision writes its stock movement in the same transaction."""
        data = await parse_body(ResolveBody)
        count = stock_count_logic.resolve(count_id, data["resolutions"], Caller.current())
        return await ok(count.to_dict(), "Discrepancies signed off")


inventory_count_management = InventoryCountHandler()
