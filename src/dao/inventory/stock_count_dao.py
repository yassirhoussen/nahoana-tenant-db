from src.core.base_dao import BaseDAO
from src.models.inventory.stock_count import StockCount


class StockCountDAO(BaseDAO):
    model_cls = StockCount
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant
