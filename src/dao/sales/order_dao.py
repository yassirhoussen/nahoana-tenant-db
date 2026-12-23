from src.core.base_dao import BaseDAO
from src.models.sales.order import Order

class OrderDAO(BaseDAO):
    model_cls = Order
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant

    @classmethod
    def find_by_delivery_date_range(cls, low=None, high=None):
        """
        Orders whose delivery_date is between two ISO date strings (either may be None), by DeliveryDateIndex:
        a Query, not a scan. Same string comparison as the list filter, so the result is the same set.
        """
        cls.require_tenant_id()
        return cls.lookup_by_index_range("DeliveryDateIndex", low, high)

    @classmethod
    def find_by_created_range(cls, low=None, high=None):
        """Orders created between two ISO strings, by CreatedAtIndex (a Query). The caller filters again for an exact day boundary."""
        cls.require_tenant_id()
        return cls.lookup_by_index_range("CreatedAtIndex", low, high)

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
