from src.core.base_dao import BaseDAO
from src.models.catalog.item import Item


class ItemDAO(BaseDAO):
    model_cls = Item
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant
    cacheable = True
