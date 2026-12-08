from src.dao.base_dao import BaseDAO
from src.models.order import Order

class OrderDAO(BaseDAO):
    model_cls = Order
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant

    @classmethod
    def save(cls, obj):
        """
        Backfill order_number on write for any order that reaches save()
        without one (missing or empty string) — e.g. legacy rows predating
        the order_number field, or any other gap in the load path. Ensures
        every update heals a missing order_number rather than persisting
        the row without one again.
        """
        cls.require_tenant_id()
        if not getattr(obj, "order_number", None):
            obj.order_number = obj.generate_unique_number(
                "OrderNumberIndex", "order_number"
            )
        return super().save(obj)
