from src.dao.base_dao import BaseDAO
from src.models.item import Item


class ItemDAO(BaseDAO):
    model_cls = Item
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant
    cacheable = True
