from src.core.base_dao import BaseDAO
from src.models.sales.pay_link_consumption import PayLinkConsumption


class PayLinkConsumptionDAO(BaseDAO):
    """Key: PayLinkConsumption.key_for(invoice_id, exp); read with
    get({"consumption_key": PayLinkConsumption.key_for(invoice_id, exp)})."""

    model_cls = PayLinkConsumption
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant
