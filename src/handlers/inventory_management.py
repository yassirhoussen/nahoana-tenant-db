"""
The stock ledger across every item (tenant feature `inventory`; docs/INVENTORY_MANAGEMENT_REQUEST.md). Mounted at
/api/inventory/stock-movements. Read-only: a movement is written by `POST /api/items/<item_id>/options/<option_id>/stock-movements`
(manual) or by an order change (automatic), never edited or deleted.

  GET /list?from=&to=&movement_type=&item_id=&option_id=&order_id=&user_id=&limit=&cursor=   newest first; `from` / `to` are ISO dates
  GET /id/<movement_id>

With the feature off, every route answers 403 FEATURE_DISABLED.
"""
from datetime import date

from quart import request

from src.dao.stock_movement_dao import StockMovementDAO
from src.exceptions import ValidationFailed
from src.handlers.base_handler import BaseHandler
from src.models.stock_movement import StockMovement
from src.utils.features import ensure_feature


def _day(name):
    text = (request.args.get(name) or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        raise ValidationFailed(f"{name} must be an ISO date (2026-12-14)") from None


class InventoryHandler(BaseHandler):
    blueprint_name = "inventory_management"
    model = StockMovement
    dao = StockMovementDAO
    searchable = ("reason", "order_id", "movement_id")
    filters = ("item_id", "option_id", "movement_type", "order_id", "user_id")
    sortable = ("created_at", "delta", "movement_type")
    default_sort = ()                    # list_records puts the newest first
    list_params = ("from", "to")
    exposes = ("list", "get")
    label = "Stock movement"
    resource = "stock movements"

    def records(self):
        ensure_feature("inventory", "Inventory management is not enabled for this workspace")
        return super().records()

    def check_found(self, record):
        ensure_feature("inventory", "Inventory management is not enabled for this workspace")

    async def list_records(self, query):
        start, end = _day("from"), _day("to")

        def keep(row):
            made = str(row.created_at)[:10]
            return (not start or made >= start) and (not end or made <= end)

        rows = sorted((r for r in self.records() if keep(r)), key=lambda r: str(r.created_at), reverse=True)
        return await self._page(rows, query)


inventory_management = InventoryHandler()
