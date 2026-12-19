from src.core.base_dao import BaseDAO
from src.models.customer.client import Client

class ClientDAO(BaseDAO):
    model_cls = Client
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant
