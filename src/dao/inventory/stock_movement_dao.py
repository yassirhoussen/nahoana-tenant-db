from src.core.base_dao import BaseDAO
from src.models.inventory.stock_movement import StockMovement


class StockMovementDAO(BaseDAO):
    model_cls = StockMovement
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant

    @classmethod
    def by_order(cls, order_id) -> list:
        """Every sale / return row of one order (OrderIdIndex), oldest first."""
        cls.require_tenant_id()
        rows = cls.get_by_secondary_key("OrderIdIndex", "order_id", order_id) or []
        return sorted(rows, key=lambda r: str(r.created_at))

    @classmethod
    def by_option(cls, option_id) -> list:
        """An option's whole history (OptionIdIndex), oldest first."""
        cls.require_tenant_id()
        rows = cls.get_by_secondary_key("OptionIdIndex", "option_id", option_id) or []
        return sorted(rows, key=lambda r: str(r.created_at))
