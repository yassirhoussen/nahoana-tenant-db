from src.dao.base_dao import BaseDAO
from src.models.discount import Discount

class DiscountDAO(BaseDAO):
    model_cls = Discount
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant
