from src.core.base_dao import BaseDAO
from src.models.catalog.market import Market


class MarketDAO(BaseDAO):
    model_cls = Market
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant
    cacheable = True