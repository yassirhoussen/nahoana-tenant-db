from src.core.base_dao import BaseDAO
from src.models.customer.inquiry import Inquiry


class InquiryDAO(BaseDAO):
    model_cls = Inquiry
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant
