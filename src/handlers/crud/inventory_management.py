"""
The stock ledger across every item (tenant feature `inventory`; docs/INVENTORY_MANAGEMENT_REQUEST.md). Mounted at
/api/inventory/stock-movements. Read-only: a movement is written by `POST /api/items/<item_id>/options/<option_id>/stock-movements`
(manual) or by an order change (automatic), never edited or deleted.

  GET /list?from=&to=&movement_type=&item_id=&option_id=&order_id=&user_id=&limit=&cursor=   newest first; `from` / `to` are ISO dates
  GET /id/<movement_id>

With the feature off, every route answers 403 FEATURE_DISABLED.
"""

from src.dao.inventory.stock_movement_dao import StockMovementDAO
from src.core.base_handler import BaseHandler
from src.models.inventory.stock_movement import StockMovement
from src.core.api.request_args import iso_date_arg
from src.business_logic.tenant.features import Features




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
        Features.ensure_inventory()
        return super().records()

    def check_found(self, record):
        Features.ensure_inventory()

    async def list_records(self, query):
        start, end = iso_date_arg("from"), iso_date_arg("to")

        def keep(row):
            made = str(row.created_at)[:10]
            return (not start or made >= start) and (not end or made <= end)

        rows = sorted((r for r in self.records() if keep(r)), key=lambda r: str(r.created_at), reverse=True)
        return await self._page(rows, query)


inventory_management = InventoryHandler()
