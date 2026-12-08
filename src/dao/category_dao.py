from src.dao.base_dao import BaseDAO
from src.models.category import Category


class CategoryDAO(BaseDAO):
    model_cls = Category
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant
    cacheable = True
