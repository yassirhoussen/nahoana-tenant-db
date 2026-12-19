from src.core.base_dao import BaseDAO
from src.models.catalog.customization_group import CustomizationGroup


class CustomizationGroupDAO(BaseDAO):
    model_cls = CustomizationGroup
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant
    cacheable = True
