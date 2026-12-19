from src.core.base_dao import BaseDAO
from src.models.customer.waitlist_entry import WaitlistEntry


class WaitlistDAO(BaseDAO):
    model_cls = WaitlistEntry
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant

    @classmethod
    def by_item(cls, item_id) -> list:
        """Every entry of one item (ItemIdIndex), oldest first."""
        cls.require_tenant_id()
        rows = cls.get_by_secondary_key("ItemIdIndex", "item_id", item_id) or []
        return sorted(rows, key=lambda r: str(r.created_at))
