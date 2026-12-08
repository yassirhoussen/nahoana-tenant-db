from src.dao.base_dao import BaseDAO
from src.models.invoice import Invoice

class InvoiceDAO(BaseDAO):
    model_cls = Invoice
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant
