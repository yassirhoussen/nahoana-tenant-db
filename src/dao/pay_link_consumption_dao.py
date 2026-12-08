from src.dao.base_dao import BaseDAO
from src.models.pay_link_consumption import PayLinkConsumption


class PayLinkConsumptionDAO(BaseDAO):
    """Key (invoice_id, exp): read with BaseDAO.get({"invoice_id": ..., "exp": ...})."""

    model_cls = PayLinkConsumption
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant
